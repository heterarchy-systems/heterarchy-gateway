"""Multiparty Discussion room spec, reference scope, and participant input schemas."""

from typing import Annotated

from pydantic import Field, Strict

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.types.console_discussion_types import (
    WireDiscussionContextPreset,
    WireDiscussionSeatProvider,
    WireDiscussionSeatRole,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import OptionalPersonaSkillIdInput


class DiscussionFrozenInstructionSnapshotSchema(StrictSchemaModel):
    """Frozen snapshot of a resolved Persona or ModeratorSystemPrompt with SHA-256 hash."""

    id: Annotated[str, Field(description="Resolved catalog identifier.", min_length=1)]
    display_name: Annotated[
        str, Field(alias="displayName", description="Resolved display name.", min_length=1)
    ]
    content: Annotated[str, Field(description="Frozen instructions text.")]
    sha256: Annotated[str, Field(description="Lowercase hex SHA-256 digest.", min_length=1)]


class DiscussionModelHistoryEntrySchema(StrictSchemaModel):
    """Historical model binding entry recorded on one participant seat."""

    provider: Annotated[WireDiscussionSeatProvider, Field(description="Target CLI provider.")]
    model_id: Annotated[
        str, Field(alias="modelId", description="CLI model identifier.", min_length=1)
    ]
    effect: Annotated[str, Field(description="Reasoning effort level.", min_length=1)]
    changed_at_ms: Annotated[
        int, Field(alias="changedAtMs", description="Assignment timestamp in Unix ms.", ge=0)
    ]
    reason: Annotated[
        str | None, Field(description="Optional reason for the model assignment or swap.")
    ]


class DiscussionReferenceScopeSchema(StrictSchemaModel):
    """Read-only reference scope attached at room level or per participant seat."""

    workspace_id: Annotated[
        str | None, Field(alias="workspaceId", description="Optional Workspace scope identifier.")
    ]
    workspace_name: Annotated[
        str | None, Field(alias="workspaceName", description="Optional Workspace display name.")
    ]
    workspace_path: Annotated[
        str | None, Field(alias="workspacePath", description="Optional read-only project path.")
    ]
    attached_documents: Annotated[
        list[str],
        Field(alias="attachedDocuments", description="Read-only attached document paths."),
    ]
    alexandria_scopes: Annotated[
        list[str],
        Field(alias="alexandriaScopes", description="Read-only Alexandria memory scopes."),
    ]
    read_only: Annotated[
        bool, Field(alias="readOnly", description="Always read-only inside Discussion runs.")
    ]


class DiscussionReferenceScopeInputSchema(ConsoleInputModel):
    """Client input specifying optional read-only reference scope for a room or seat."""

    workspace_id: Annotated[
        str | None,
        Strict(),
        Field(
            alias="workspaceId",
            description="Workspace scope id; required, null for no workspace.",
            max_length=128,
        ),
    ]
    workspace_name: Annotated[
        str | None,
        Strict(),
        Field(
            alias="workspaceName",
            description="Workspace name; required, null for no workspace.",
            max_length=200,
        ),
    ]
    workspace_path: Annotated[
        str | None,
        Strict(),
        Field(
            alias="workspacePath",
            description="Read-only folder path; required, null for no folder.",
            max_length=4096,
        ),
    ]
    attached_documents: Annotated[
        list[str] | None,
        Field(alias="attachedDocuments", description="Read-only attached document paths."),
    ] = None
    alexandria_scopes: Annotated[
        list[str] | None,
        Field(alias="alexandriaScopes", description="Read-only Alexandria memory scopes."),
    ] = None
    read_only: Annotated[
        bool,
        Strict(),
        Field(alias="readOnly", description="Enforce read-only access during discussion."),
    ] = True


class DiscussionParticipantAssistantSchema(StrictSchemaModel):
    """Backstage assistant model attached to a debater participant."""

    id: Annotated[str, Field(description="Catalog assistant model identifier.", min_length=1)]
    label: Annotated[str | None, Field(description="Optional assistant display label.")]
    provider: Annotated[WireDiscussionSeatProvider, Field(description="Assistant CLI provider.")]
    model_id: Annotated[
        str, Field(alias="modelId", description="Assistant CLI model identifier.", min_length=1)
    ]
    effect: Annotated[str, Field(description="Assistant reasoning effort.", min_length=1)]
    attached_skills: Annotated[
        list[str],
        Field(
            alias="attachedSkills",
            description="Optional assistant-only attached skill identifiers.",
        ),
    ]


class DiscussionParticipantAssistantInputSchema(ConsoleInputModel):
    """Client input configuring backstage research assistant on a debater participant."""

    id: Annotated[
        str,
        Strict(),
        Field(description="Catalog assistant model id.", min_length=1, max_length=128),
    ]
    label: Annotated[
        str | None,
        Strict(),
        Field(description="Display label; required, null for none.", max_length=120),
    ]
    provider: Annotated[WireDiscussionSeatProvider, Field(description="Assistant CLI provider.")]
    model_id: Annotated[
        str,
        Strict(),
        Field(alias="modelId", description="Assistant CLI model id.", min_length=1, max_length=128),
    ]
    effect: Annotated[
        str, Strict(), Field(description="Assistant reasoning effort.", min_length=1, max_length=64)
    ]
    attached_skills: Annotated[
        list[str],
        Field(
            alias="attachedSkills",
            default_factory=list,
            description="Optional assistant-only attached skill identifiers.",
        ),
    ]


class DiscussionParticipantSpecSchema(StrictSchemaModel):
    """Unified multi-party participant seat specification persisted in DiscussionSpec."""

    participant_id: Annotated[
        str, Field(alias="participantId", description="Stable seat identifier.", min_length=1)
    ]
    display_name: Annotated[
        str, Field(alias="displayName", description="Participant display name.", min_length=1)
    ]
    role: Annotated[
        WireDiscussionSeatRole, Field(description="Participant role (debater/moderator).")
    ]
    provider: Annotated[WireDiscussionSeatProvider, Field(description="Target CLI provider.")]
    model_id: Annotated[
        str, Field(alias="modelId", description="CLI model identifier.", min_length=1)
    ]
    effect: Annotated[str, Field(description="Reasoning effort level.", min_length=1)]
    model_history: Annotated[
        list[DiscussionModelHistoryEntrySchema],
        Field(alias="modelHistory", description="Recorded model binding history for this seat."),
    ]
    persona_id: Annotated[
        str | None, Field(alias="personaId", description="Selected persona identifier.")
    ]
    persona_snapshot: Annotated[
        DiscussionFrozenInstructionSnapshotSchema | None,
        Field(alias="personaSnapshot", description="Frozen persona snapshot with SHA-256."),
    ]
    moderator_system_prompt_id: Annotated[
        str | None,
        Field(
            alias="moderatorSystemPromptId",
            description="Selected moderator system prompt id (moderator seat only).",
        ),
    ]
    moderator_system_prompt_snapshot: Annotated[
        DiscussionFrozenInstructionSnapshotSchema | None,
        Field(
            alias="moderatorSystemPromptSnapshot",
            description="Frozen moderator system prompt snapshot (moderator seat only).",
        ),
    ]
    attached_skills: Annotated[
        list[str],
        Field(alias="attachedSkills", description="Optional seat-level attached skill ids."),
    ]
    reference_scope: Annotated[
        DiscussionReferenceScopeSchema | None,
        Field(alias="referenceScope", description="Optional seat-level read-only reference scope."),
    ]
    assistant_count: Annotated[
        int,
        Field(alias="assistantCount", description="Backstage assistant count (0..=3).", ge=0, le=3),
    ]
    assistant: Annotated[
        DiscussionParticipantAssistantSchema | None,
        Field(description="Configured backstage assistant when assistantCount > 0."),
    ]


class DiscussionParticipantSpecInputSchema(ConsoleInputModel):
    """Client input defining one participant seat in a multi-party Discussion roster."""

    participant_id: Annotated[
        str,
        Strict(),
        Field(
            alias="participantId",
            description="Stable seat identifier.",
            min_length=1,
            max_length=64,
        ),
    ]
    display_name: Annotated[
        str,
        Strict(),
        Field(
            alias="displayName",
            description="Participant display name.",
            min_length=1,
            max_length=120,
        ),
    ]
    role: Annotated[
        WireDiscussionSeatRole, Field(description="Participant role (debater/moderator).")
    ]
    provider: Annotated[WireDiscussionSeatProvider, Field(description="Target CLI provider.")]
    model_id: Annotated[
        str,
        Strict(),
        Field(alias="modelId", description="CLI model identifier.", min_length=1, max_length=128),
    ]
    effect: Annotated[
        str, Strict(), Field(description="Reasoning effort level.", min_length=1, max_length=64)
    ]
    persona_id: Annotated[
        str | None,
        Strict(),
        Field(
            alias="personaId",
            description="Persona id for this seat; required, null for none.",
            max_length=64,
        ),
    ]
    moderator_system_prompt_id: Annotated[
        str | None,
        Strict(),
        Field(
            alias="moderatorSystemPromptId",
            description=(
                "Moderator-only system prompt protocol id; required, null for none and "
                "always null on debaters."
            ),
            max_length=64,
        ),
    ]
    attached_skills: Annotated[
        list[str],
        Field(
            alias="attachedSkills",
            description="Seat-level skill identifiers; an empty list for none.",
        ),
    ]
    reference_scope: Annotated[
        DiscussionReferenceScopeInputSchema | None,
        Field(
            alias="referenceScope",
            description="Seat-level read-only reference scope; required, null for none.",
        ),
    ]
    assistant_count: Annotated[
        int,
        Strict(),
        Field(
            alias="assistantCount",
            description="Silent backstage assistant count (0..=3; Moderator must be 0).",
            ge=0,
            le=3,
        ),
    ] = 0
    assistant: Annotated[
        DiscussionParticipantAssistantInputSchema | None,
        Field(
            description=("Backstage assistant spec; required, null only when assistantCount is 0.")
        ),
    ]
    # exclude: saved schedule actions are returned to the Page and must not echo this request-only key.
    persona_skill_id: Annotated[
        OptionalPersonaSkillIdInput,
        Field(
            alias="personaSkillId",
            description="Mission Persona skill ID of the seated team member; null for none.",
            exclude=True,
        ),
    ] = None


class DiscussionSpecSchema(StrictSchemaModel):
    """Frozen multi-party session specification persisted at creation or spec revision bump."""

    spec_revision: Annotated[
        int, Field(alias="specRevision", description="Monotonic frozen spec revision.", ge=0)
    ]
    legacy_triad_upgraded: Annotated[
        bool,
        Field(
            alias="legacyTriadUpgraded",
            description="True when auto-promoted from a paused legacy 3-seat session.",
        ),
    ]
    protocol_id: Annotated[
        str, Field(alias="protocolId", description="Active moderator protocol identifier.")
    ]
    context_preset: Annotated[
        WireDiscussionContextPreset,
        Field(
            alias="contextPreset",
            description="Frozen context window and skill budget preset ('standard' or 'deep').",
        ),
    ]
    moderator_system_prompt: Annotated[
        DiscussionFrozenInstructionSnapshotSchema | None,
        Field(
            alias="moderatorSystemPrompt", description="Frozen moderator system prompt snapshot."
        ),
    ]
    participants: Annotated[
        list[DiscussionParticipantSpecSchema],
        Field(description="Frozen variable roster (2..=8 debaters + 1 moderator)."),
    ]
    reference_scope: Annotated[
        DiscussionReferenceScopeSchema | None,
        Field(alias="referenceScope", description="Room-level read-only reference scope."),
    ]
    max_concurrency: Annotated[
        int, Field(alias="maxConcurrency", description="Session parallel execution cap.", ge=1)
    ]
    frozen_at_ms: Annotated[
        int, Field(alias="frozenAtMs", description="Spec freeze timestamp in Unix ms.", ge=0)
    ]
    spec_sha256: Annotated[
        str, Field(alias="specSha256", description="SHA-256 digest of the canonical frozen spec.")
    ]


class DiscussionInputBaselineSchema(StrictSchemaModel):
    """Immutable input baseline captured before each parallel phase barrier."""

    baseline_id: Annotated[
        str, Field(alias="baselineId", description="Unique baseline identifier.")
    ]
    epoch_number: Annotated[
        int, Field(alias="epochNumber", description="1-based epoch number.", ge=1)
    ]
    phase_id: Annotated[
        str, Field(alias="phaseId", description="Phase identifier for this baseline.")
    ]
    goal_sha256: Annotated[
        str, Field(alias="goalSha256", description="SHA-256 of discussion goal.")
    ]
    applied_intervention_seqs: Annotated[
        list[int],
        Field(
            alias="appliedInterventionSeqs", description="Intervention seqs included in baseline."
        ),
    ]
    isolated_cwd: Annotated[
        bool,
        Field(alias="isolatedCwd", description="True when running in an empty isolated directory."),
    ]
    workspace_path: Annotated[
        str | None, Field(alias="workspacePath", description="Attached read-only workspace path.")
    ]
    workspace_head_digest: Annotated[
        str | None,
        Field(alias="workspaceHeadDigest", description="HEAD/worktree digest if attached."),
    ]
    auto_instruction_hashes: Annotated[
        list[str],
        Field(
            alias="autoInstructionHashes",
            description="Hashes of auto-loaded workspace instruction files if attached.",
        ),
    ]
    captured_at_ms: Annotated[
        int, Field(alias="capturedAtMs", description="Capture timestamp in Unix ms.", ge=0)
    ]


class ParticipantModelSwapInputSchema(ConsoleInputModel):
    """Explicit failed-seat model swap submitted when resuming a paused Discussion."""

    participant_id: Annotated[
        str,
        Strict(),
        Field(
            alias="participantId", description="Target participant id.", min_length=1, max_length=64
        ),
    ]
    provider: Annotated[WireDiscussionSeatProvider, Field(description="Replacement CLI provider.")]
    model_id: Annotated[
        str,
        Strict(),
        Field(
            alias="modelId", description="Replacement CLI model id.", min_length=1, max_length=128
        ),
    ]
    effect: Annotated[
        str,
        Strict(),
        Field(description="Replacement reasoning effort.", min_length=1, max_length=64),
    ]
    reason: Annotated[
        str,
        Strict(),
        Field(description="Reason for swapping the seat model; may be empty.", max_length=240),
    ]
