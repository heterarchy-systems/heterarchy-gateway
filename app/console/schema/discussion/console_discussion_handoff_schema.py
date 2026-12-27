"""Strict schemas for Discussion v2 resume, fork, plan-handoff, ADR, and citations."""

from typing import Annotated

from pydantic import Field, JsonValue, Strict, model_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.discussion.console_discussion_blueprint_schema import (
    DagBlueprintHandoffSchema,
)
from app.console.schema.discussion.console_discussion_multiparty_spec_schema import (
    DiscussionParticipantSpecInputSchema,
    DiscussionReferenceScopeInputSchema,
    ParticipantModelSwapInputSchema,
)
from app.console.schema.discussion.console_discussion_request_schema import (
    DiscussionModelsInputSchema,
)
from app.console.schema.discussion.console_discussion_schema import DiscussionAdrReceiptSchema
from app.console.schema.types.console_discussion_types import (
    WireDiscussionCitationKind,
    WireDiscussionContextPreset,
    WireDiscussionPauseResolutionAction,
    WireDiscussionRecommendedMode,
    WireDiscussionScheduleActionKind,
    WireDiscussionScheduleTriggerKind,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionBudgetEnum
from app.shared.types.wire_scalar_types import fill_optional_wire_keys


class ResumeDiscussionRequest(ConsoleInputModel):
    """Resume a halted or partial Discussion session with optional replacement seat models."""

    models: Annotated[
        DiscussionModelsInputSchema | None,
        Field(
            description=(
                "Updated 3-to-6-seat model configuration for resume; required, null "
                "keeps the current one."
            )
        ),
    ]
    participant_model_swaps: Annotated[
        tuple[ParticipantModelSwapInputSchema, ...],
        Field(
            alias="participantModelSwaps",
            description="Optional per-participant replacement models when resuming from failure.",
        ),
    ] = ()
    pause_resolution: Annotated[
        WireDiscussionPauseResolutionAction | None,
        Field(
            alias="pauseResolution",
            description="Optional explicit pause resolution action (retry/swap/defer/finish_partial).",
        ),
    ] = None
    extra_call_budget: Annotated[
        int | None,
        Field(
            alias="extraCallBudget",
            description="Optional explicit user-authorized budget top-up (1..=128).",
            ge=1,
            le=128,
        ),
    ] = None


class ForkDiscussionRequest(ConsoleInputModel):
    """Fork a Discussion session at an inclusive turn sequence or phase boundary into a new branch."""

    up_to_turn_seq: Annotated[
        int,
        Field(
            alias="upToTurnSeq",
            description="1-based inclusive turn sequence copied into the new branch (0 allowed when upToPhaseId is set).",
            ge=0,
        ),
    ]
    up_to_phase_id: Annotated[
        str | None,
        Field(
            alias="upToPhaseId",
            description="Optional phase identifier for non-linear Fork slicing.",
            max_length=128,
        ),
    ] = None
    branch_label: Annotated[
        str,
        Field(
            alias="branchLabel",
            description="Display label for the forked discussion branch.",
            min_length=1,
            max_length=160,
        ),
    ]
    steering_prompt: Annotated[
        str | None,
        Field(
            alias="steeringPrompt",
            description=(
                "Human steering prompt starting a new branch round; required, null for none."
            ),
            max_length=32_000,
        ),
    ]
    models: Annotated[
        DiscussionModelsInputSchema | None,
        Field(
            description=(
                "3-to-6-seat model override for the forked branch; required, null keeps"
                " the parent models."
            )
        ),
    ]
    participants: Annotated[
        list[DiscussionParticipantSpecInputSchema] | None,
        Field(description="Optional multi-party roster override for the forked branch."),
    ] = None
    moderator_system_prompt_id: Annotated[
        str | None,
        Field(
            alias="moderatorSystemPromptId",
            description="Optional moderator system prompt override for the forked branch.",
            max_length=64,
        ),
    ] = None
    reference_scope: Annotated[
        DiscussionReferenceScopeInputSchema | None,
        Field(
            alias="referenceScope",
            description="Optional read-only reference scope override for the forked branch.",
        ),
    ] = None
    attached_skills: Annotated[
        tuple[str, ...] | None,
        Field(
            alias="attachedSkills",
            description="Optional room-level skill identifiers override for the forked branch.",
        ),
    ] = None
    workspace_id: Annotated[
        str | None,
        Strict(),
        Field(
            alias="workspaceId",
            description="Optional Workspace scope id override for the forked branch.",
            max_length=128,
        ),
    ] = None
    workspace_name: Annotated[
        str | None,
        Strict(),
        Field(
            alias="workspaceName",
            description="Optional Workspace display name override for the forked branch.",
            max_length=200,
        ),
    ] = None
    workspace_path: Annotated[
        str | None,
        Strict(),
        Field(
            alias="workspacePath",
            description="Optional read-only project root override for the forked branch.",
            max_length=4096,
        ),
    ] = None
    apply_current_prompt_bundle: Annotated[
        bool,
        Strict(),
        Field(
            alias="applyCurrentPromptBundle",
            description="Explicitly apply current bundled prompt assets when forking an incompatible or legacy session.",
        ),
    ] = False
    context_preset: Annotated[
        WireDiscussionContextPreset | None,
        Field(
            alias="contextPreset",
            description="Optional context window and skill budget preset override ('standard' or 'deep').",
        ),
    ] = None


class PlanDiscussionHandoffRequest(ConsoleInputModel):
    """Request Moderator synthesis of an implementation plan prompt from a discussion."""

    additional_instructions: Annotated[
        str | None,
        Field(
            alias="additionalInstructions",
            description=(
                "Extra constraints for Moderator plan synthesis; required, null for none."
            ),
            max_length=32_000,
        ),
    ]


class ScheduleDiscussionHandoffRequest(ConsoleInputModel):
    """Request Moderator synthesis of an autonomous schedule draft from a discussion."""

    additional_instructions: Annotated[
        str | None,
        Field(
            alias="additionalInstructions",
            description=(
                "Extra constraints for Moderator schedule synthesis; required, null for none."
            ),
            max_length=32_000,
        ),
    ]


_SCHEDULE_HANDOFF_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("cronExpression", None),
    ("offsetMinutes", None),
    ("escalationReason", None),
)
_PLAN_HANDOFF_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("planId", None),
    ("dagBlueprint", None),
)


def _normalize_schedule_handoff_response(value: JsonValue) -> JsonValue:
    """Populate explicit None for omitted nullable fields on schedule-handoff responses.

    Args:
        value: Unvalidated schedule-handoff JSON payload from Orchestration.
    Return:
        Normalized JSON payload ready for strict validation.
    """
    result = fill_optional_wire_keys(value=value, defaults=_SCHEDULE_HANDOFF_OPTIONAL_KEYS)
    return result


class DiscussionScheduleHandoffResponse(StrictSchemaModel):
    """Synthesized autonomous recurring or follow-up schedule draft produced by Moderator."""

    session_id: Annotated[
        str, Field(alias="sessionId", description="Source Discussion session id.", min_length=1)
    ]
    moderator_model: Annotated[
        str,
        Field(
            alias="moderatorModel",
            description="Moderator model identifier that synthesized the schedule draft.",
            min_length=1,
        ),
    ]
    schedule_title: Annotated[
        str,
        Field(
            alias="scheduleTitle",
            description="Synthesized schedule title.",
            min_length=1,
            max_length=160,
        ),
    ]
    recommended_action_kind: Annotated[
        WireDiscussionScheduleActionKind,
        Field(
            alias="recommendedActionKind",
            description="Recommended scheduled action kind: discussion, chat, or dag.",
        ),
    ]
    trigger_kind: Annotated[
        WireDiscussionScheduleTriggerKind,
        Field(alias="triggerKind", description="Recommended trigger kind: once or cron."),
    ]
    cron_expression: Annotated[
        str | None,
        Field(
            alias="cronExpression",
            description="Validated five-field cron expression when triggerKind is cron.",
        ),
    ]
    offset_minutes: Annotated[
        int | None,
        Field(
            alias="offsetMinutes",
            description="Minutes offset (5..43200) when triggerKind is once.",
            ge=5,
            le=43_200,
        ),
    ]
    agenda_prompt: Annotated[
        str,
        Field(
            alias="agendaPrompt",
            description="Synthesized agenda or execution prompt.",
            min_length=1,
            max_length=4_000,
        ),
    ]
    discussion_max_rounds: Annotated[
        int,
        Field(
            alias="discussionMaxRounds",
            description="Recommended max rounds for discussion schedules (2..6).",
            ge=2,
            le=6,
        ),
    ]
    dag_write_access: Annotated[
        bool,
        Field(alias="dagWriteAccess", description="Whether DAG action requests workspace writes."),
    ]
    inject_prior_summary: Annotated[
        bool,
        Field(
            alias="injectPriorSummary",
            description=(
                "Whether the next runs carry the latest completed result summary:"
                " after a meeting's goal, before a chat message or DAG prompt."
            ),
        ),
    ]
    requires_ceo_approval: Annotated[
        bool,
        Field(
            alias="requiresCeoApproval",
            description="True when Moderator flags critical strategic/risk/external mutation.",
        ),
    ]
    escalation_reason: Annotated[
        str | None,
        Field(
            alias="escalationReason",
            description="Explanation when CEO approval is recommended.",
            max_length=500,
        ),
    ]
    generated_at_ms: Annotated[
        int, Field(alias="generatedAtMs", description="Generation epoch milliseconds.", ge=0)
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_nullable_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None for omitted nullable fields before strict validation.

        Args:
            value: Unvalidated schedule-handoff JSON payload from Orchestration.
        Return:
            Normalized JSON payload.
        """
        result = _normalize_schedule_handoff_response(value=value)
        return result


class CreateDiscussionCompactionRequest(ConsoleInputModel):
    """Request Moderator compaction synthesis across recorded Discussion turns."""

    focus_note: Annotated[
        str | None,
        Field(
            alias="focusNote",
            description=(
                "Moderator focus note guiding the compaction summary; required, null for none."
            ),
            max_length=32_000,
        ),
    ]


class DiscussionPlanHandoffResponse(StrictSchemaModel):
    """Synthesized implementation execution plan produced by the Discussion Moderator."""

    plan_id: Annotated[
        str | None,
        Field(
            alias="planId",
            description="Persisted plan history entry identifier when recorded.",
            min_length=1,
        ),
    ]
    session_id: Annotated[
        str, Field(alias="sessionId", description="Source Discussion session id.", min_length=1)
    ]
    moderator_model: Annotated[
        str,
        Field(
            alias="moderatorModel",
            description="Moderator model identifier that synthesized the plan.",
            min_length=1,
        ),
    ]
    plan_title: Annotated[
        str, Field(alias="planTitle", description="Synthesized plan title.", min_length=1)
    ]
    plan_prompt: Annotated[
        str,
        Field(
            alias="planPrompt",
            description="Structured implementation execution prompt.",
            min_length=1,
        ),
    ]
    recommended_mode: Annotated[
        WireDiscussionRecommendedMode,
        Field(alias="recommendedMode", description="Recommended execution mode (dag)."),
    ]
    cited_paths: Annotated[
        list[str],
        Field(
            alias="citedPaths", description="Workspace paths referenced by the synthesized plan."
        ),
    ]
    dag_blueprint: Annotated[
        DagBlueprintHandoffSchema | None,
        Field(
            alias="dagBlueprint",
            description="Optional G1 typed DAG blueprint with disjoint parallel writeFiles.",
        ),
    ]
    generated_at_ms: Annotated[
        int, Field(alias="generatedAtMs", description="Generation epoch milliseconds.", ge=0)
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_plan_fields(cls, value: JsonValue) -> JsonValue:
        """Populate omitted optional planId and dagBlueprint fields with None for legacy compat.

        Args:
            value: Unvalidated plan-handoff JSON payload from Orchestration.
        Return:
            Normalized JSON payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_PLAN_HANDOFF_OPTIONAL_KEYS)
        return result


class CreateDiscussionAdrDraftRequest(ConsoleInputModel):
    """Request Moderator authoring of an Architecture Decision Record (ADR) draft."""

    project_slug: Annotated[
        str | None,
        Field(
            alias="projectSlug",
            description=(
                "Workspace/project slug hint for ADR path suggestion; required, null for none."
            ),
            max_length=200,
        ),
    ]


class DiscussionAdrDraftResponse(StrictSchemaModel):
    """Moderator-authored ADR Markdown draft awaiting explicit human approval."""

    session_id: Annotated[
        str, Field(alias="sessionId", description="Source Discussion session id.", min_length=1)
    ]
    moderator_model: Annotated[
        str,
        Field(
            alias="moderatorModel",
            description="Moderator model identifier that drafted the ADR.",
            min_length=1,
        ),
    ]
    title: Annotated[str, Field(description="Suggested ADR note title.", min_length=1)]
    suggested_path: Annotated[
        str,
        Field(
            alias="suggestedPath",
            description="Suggested Vault-relative Markdown path.",
            min_length=1,
        ),
    ]
    tags: Annotated[list[str], Field(description="Suggested Alexandria note tags.")]
    markdown_body: Annotated[
        str,
        Field(alias="markdownBody", description="Generated ADR Markdown body.", min_length=1),
    ]
    approval_token: Annotated[
        str,
        Field(
            alias="approvalToken",
            description="Idempotency approval token required for human ADR commit.",
            min_length=1,
        ),
    ]
    generated_at_ms: Annotated[
        int, Field(alias="generatedAtMs", description="Draft generation epoch milliseconds.", ge=0)
    ]


class CommitDiscussionAdrRequest(ConsoleInputModel):
    """Human-reviewed and explicitly approved ADR commit payload sent to Alexandria."""

    title: Annotated[str, Field(description="Final ADR note title.", min_length=1, max_length=300)]
    path: Annotated[
        str, Field(description="Target Vault-relative Markdown path.", min_length=1, max_length=512)
    ]
    project: Annotated[
        str | None,
        Field(
            description=(
                "Alexandria project slug; required, null when the ADR belongs to no project."
            ),
            max_length=200,
        ),
    ]
    tags: Annotated[list[str], Field(description="Final ADR tags.")]
    markdown_body: Annotated[
        str,
        Field(alias="markdownBody", description="Reviewed ADR Markdown body.", min_length=1),
    ]
    approval_token: Annotated[
        str,
        Field(
            alias="approvalToken",
            description="Non-empty approval token issued with the ADR draft.",
        ),
    ]
    human_approved: Annotated[
        bool,
        Strict(),
        Field(
            alias="humanApproved",
            description="Must be explicitly true to authorize saving to Alexandria.",
        ),
    ]


class CommitDiscussionAdrResponse(StrictSchemaModel):
    """Receipt returned after persisting a human-approved ADR to Alexandria and Orchestration."""

    session_id: Annotated[
        str, Field(alias="sessionId", description="Discussion session identifier.", min_length=1)
    ]
    receipt: Annotated[
        DiscussionAdrReceiptSchema,
        Field(description="Persisted Alexandria ADR note receipt."),
    ]


class VerifyDiscussionCitationsRequest(StrictSchemaModel):
    """Verify file paths and URLs cited in Discussion turns against a workspace root."""

    workspace_path: Annotated[
        str,
        Field(
            alias="workspacePath",
            description="Absolute local workspace directory root.",
            min_length=1,
            max_length=4096,
        ),
    ]
    targets: Annotated[
        list[str],
        Field(
            description="Ordered citation target strings extracted from Discussion turns.",
            max_length=int(DiscussionBudgetEnum.MAX_CITATION_TARGETS),
        ),
    ]


class DiscussionCitationCheckItem(StrictSchemaModel):
    """Verification status and normalized coordinates for one cited target."""

    raw_target: Annotated[
        str, Field(alias="rawTarget", description="Original target string supplied by caller.")
    ]
    kind: Annotated[WireDiscussionCitationKind, Field(description="Target kind: file or url.")]
    verified: Annotated[
        bool, Field(description="True when target exists safely inside workspace or is valid URL.")
    ]
    relative_path: Annotated[
        str | None,
        Field(
            alias="relativePath",
            description="Normalized workspace-relative path when verified as a file.",
        ),
    ]
    start_line: Annotated[
        int | None, Field(alias="startLine", description="Optional 1-based start line.", ge=1)
    ]
    end_line: Annotated[
        int | None, Field(alias="endLine", description="Optional 1-based end line.", ge=1)
    ]
    total_lines: Annotated[
        int | None,
        Field(alias="totalLines", description="Line count of verified UTF-8 file.", ge=0),
    ]
    reason: Annotated[
        str | None, Field(description="Sanitized reason when citation could not be verified.")
    ]


class VerifyDiscussionCitationsResponse(StrictSchemaModel):
    """Response returned by POST /diagnostics/console/discussion/verify-citations."""

    items: Annotated[
        list[DiscussionCitationCheckItem],
        Field(description="Verification outcomes preserving request target order."),
    ]


class ReadDiscussionSourceSnippetRequest(ConsoleInputModel):
    """Read a bounded line-numbered UTF-8 preview window for one cited workspace file."""

    workspace_path: Annotated[
        str,
        Field(
            alias="workspacePath",
            description="Absolute local workspace directory root.",
            min_length=1,
            max_length=4096,
        ),
    ]
    relative_path: Annotated[
        str,
        Field(
            alias="relativePath",
            description="Workspace-relative file path to preview.",
            min_length=1,
            max_length=2048,
        ),
    ]
    start_line: Annotated[
        int | None,
        Field(
            alias="startLine",
            description="1-based focus start line; required, null for no focus.",
            ge=1,
        ),
    ]
    end_line: Annotated[
        int | None,
        Field(
            alias="endLine",
            description="1-based focus end line; required, null for no end line.",
            ge=1,
        ),
    ]


class DiscussionSnippetLine(StrictSchemaModel):
    """One line-numbered source line returned for citation preview."""

    line_number: Annotated[
        int, Field(alias="lineNumber", description="1-based source line number.", ge=1)
    ]
    content: Annotated[str, Field(description="UTF-8 line text without trailing newline.")]


class ReadDiscussionSourceSnippetResponse(StrictSchemaModel):
    """Response returned by POST /diagnostics/console/discussion/source-snippet."""

    relative_path: Annotated[
        str,
        Field(
            alias="relativePath",
            description="Canonical workspace-relative file path.",
            min_length=1,
        ),
    ]
    start_line: Annotated[
        int, Field(alias="startLine", description="1-based start line of snippet window.", ge=0)
    ]
    end_line: Annotated[
        int, Field(alias="endLine", description="1-based end line of snippet window.", ge=0)
    ]
    total_lines: Annotated[
        int, Field(alias="totalLines", description="Total UTF-8 line count of file.", ge=0)
    ]
    lines: Annotated[
        list[DiscussionSnippetLine],
        Field(description="Bounded line-numbered source preview lines."),
    ]
