"""Request, seat input, and persona selection schemas for Console Discussion Arena."""

from dataclasses import dataclass
from typing import Annotated, Self

from pydantic import AliasChoices, Field, Strict, field_validator, model_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.discussion.console_discussion_epoch_schema import (
    RecordDiscussionPlanLaunchSchema,
)
from app.console.schema.discussion.console_discussion_multiparty_spec_schema import (
    DiscussionParticipantSpecInputSchema,
    DiscussionReferenceScopeInputSchema,
)
from app.console.schema.discussion.console_discussion_schema import DiscussionAdrReceiptSchema
from app.console.schema.types.console_discussion_types import (
    WireDiscussionContextPreset,
    WireDiscussionInterventionKind,
    WireDiscussionPremiseOverrideMode,
    WireDiscussionRound1Mode,
    WireDiscussionSeatProvider,
)
from app.console.utils.media_staging_utils import validate_staged_image_paths
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionBudgetEnum
from app.shared.types.wire_scalar_types import OptionalPersonaSkillIdInput


class DiscussionSeatAssistantInputSchema(ConsoleInputModel):
    """Client input configuring the silent backstage assistant model for one debater seat."""

    id: Annotated[
        str,
        Strict(),
        Field(description="Catalog assistant model identifier.", min_length=1, max_length=128),
    ]
    label: Annotated[
        str | None,
        Strict(),
        Field(description="Assistant display label; required, null for none."),
    ]
    provider: Annotated[
        WireDiscussionSeatProvider, Field(description="Target CLI provider for assistant runs.")
    ]
    model_id: Annotated[
        str,
        Strict(),
        Field(
            alias="modelId",
            description="CLI model flag identifier for assistant runs.",
            min_length=1,
            max_length=128,
        ),
    ]
    effect: Annotated[
        str,
        Strict(),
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
            default_factory=list,
            description="Optional assistant-only attached skill identifiers.",
        ),
    ]


class DiscussionSeatSpecInputSchema(ConsoleInputModel):
    """Client input configuring model, effect, and optional backstage assistants for one seat."""

    id: Annotated[
        str,
        Strict(),
        Field(description="Catalog model identifier.", min_length=1, max_length=128),
    ]
    label: Annotated[
        str | None, Strict(), Field(description="Display label; required, null for none.")
    ]
    provider: Annotated[WireDiscussionSeatProvider, Field(description="Target CLI provider.")]
    model_id: Annotated[
        str,
        Strict(),
        Field(
            alias="modelId",
            description="CLI model flag identifier.",
            min_length=1,
            max_length=128,
        ),
    ]
    effect: Annotated[
        str,
        Strict(),
        Field(description="Reasoning effort level.", min_length=1, max_length=64),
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
        DiscussionSeatAssistantInputSchema | None,
        Field(
            description=(
                "Backstage assistant model spec; required, null only when assistantCount is 0."
            )
        ),
    ]
    attached_skills: Annotated[
        list[str],
        Field(
            alias="attachedSkills",
            default_factory=list,
            description="Optional seat-scoped attached skill identifiers.",
            max_length=16,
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


class DiscussionModelsInputSchema(ConsoleInputModel):
    """Model input configuration (3-seat Triad or 4-to-6-seat Roundtable) for create, resume, or fork."""

    a: Annotated[DiscussionSeatSpecInputSchema, Field(description="Participant A seat.")]
    moderator: Annotated[DiscussionSeatSpecInputSchema, Field(description="Moderator seat.")]
    b: Annotated[DiscussionSeatSpecInputSchema, Field(description="Participant B seat.")]
    c: Annotated[
        DiscussionSeatSpecInputSchema | None,
        Field(description="Optional Participant C seat for 4-to-6-seat Roundtable sessions."),
    ] = None
    d: Annotated[
        DiscussionSeatSpecInputSchema | None,
        Field(description="Optional Participant D seat for 5-to-6-seat Roundtable sessions."),
    ] = None
    e: Annotated[
        DiscussionSeatSpecInputSchema | None,
        Field(description="Optional Participant E seat for 6-seat Roundtable sessions."),
    ] = None


class DiscussionRequestedPersonasSchema(ConsoleInputModel):
    """Optional persona selections supplied when creating a Discussion session."""

    a: Annotated[
        str | None,
        Field(description="Persona id for Participant A; required, null for none.", max_length=128),
    ]
    moderator: Annotated[
        str | None,
        Field(description="Persona id for Moderator; required, null for none.", max_length=128),
    ]
    b: Annotated[
        str | None,
        Field(description="Persona id for Participant B; required, null for none.", max_length=128),
    ]
    c: Annotated[
        str | None, Field(description="Optional persona id for Participant C.", max_length=128)
    ] = None
    d: Annotated[
        str | None, Field(description="Optional persona id for Participant D.", max_length=128)
    ] = None
    e: Annotated[
        str | None, Field(description="Optional persona id for Participant E.", max_length=128)
    ] = None
    triad_persona_id: Annotated[
        str | None,
        Field(
            alias="triadPersonaId",
            description="Triad or roundtable persona pack identifier; required, null for none.",
            max_length=128,
        ),
    ]


@dataclass(frozen=True, slots=True, kw_only=True)
class LegacyModelsRosterDto:
    """Validated legacy 3-to-6-seat Discussion roster keyed by named model slots."""

    models: DiscussionModelsInputSchema


@dataclass(frozen=True, slots=True, kw_only=True)
class MultipartyRosterDto:
    """Validated unified multi-party Discussion roster with optional legacy model fallback."""

    participants: tuple[DiscussionParticipantSpecInputSchema, ...]
    legacy_models: DiscussionModelsInputSchema | None


type DiscussionRosterDto = LegacyModelsRosterDto | MultipartyRosterDto


class CreateDiscussionRequest(ConsoleInputModel):
    """Public Gateway request creating and starting an Orchestration Discussion session."""

    request_id: Annotated[
        str | None,
        Field(alias="requestId", description="Client correlation id; required, null for none."),
    ]
    goal: Annotated[str, Field(description="Discussion prompt or question.", min_length=1)]
    preset_id: Annotated[
        str | None,
        Field(
            alias="presetId", description="Discussion harness preset slug; required, null for none."
        ),
    ]
    context_preset: Annotated[
        WireDiscussionContextPreset | None,
        Field(
            alias="contextPreset",
            description="Optional context window and skill budget preset ('standard' or 'deep').",
        ),
    ] = None
    max_rounds: Annotated[
        int | None,
        Field(
            alias="maxRounds",
            description="Max rounds override; required, null uses the harness default.",
            ge=2,
            le=16,
        ),
    ]
    round1_mode: Annotated[
        WireDiscussionRound1Mode | None,
        Field(
            alias="round1Mode",
            description=(
                "Optional Round 1 execution mode ('parallel' or 'sequential') "
                "for 4-to-6-seat Roundtable discussions."
            ),
        ),
    ] = None
    models: Annotated[
        DiscussionModelsInputSchema | None,
        Field(
            description=(
                "3-seat Triad or 4-to-6-seat Roundtable model assignment; required, "
                "null only when participants are given."
            )
        ),
    ]
    participants: Annotated[
        list[DiscussionParticipantSpecInputSchema] | None,
        Field(description="Optional unified multi-party roster (2..=8 debaters + 1 moderator)."),
    ] = None
    moderator_system_prompt_id: Annotated[
        str | None,
        Field(
            alias="moderatorSystemPromptId",
            description="Optional Moderator-only system prompt protocol identifier.",
            max_length=64,
        ),
    ] = None
    reference_scope: Annotated[
        DiscussionReferenceScopeInputSchema | None,
        Field(
            alias="referenceScope",
            description="Optional read-only room reference scope.",
        ),
    ] = None
    total_call_budget: Annotated[
        int | None,
        Field(
            alias="totalCallBudget",
            description="Optional total model call budget override (minimum 2N+3).",
            ge=int(DiscussionBudgetEnum.MIN_TOTAL_CALL_BUDGET),
            le=int(DiscussionBudgetEnum.MAX_TOTAL_CALL_BUDGET),
        ),
    ] = None
    max_concurrency: Annotated[
        int | None,
        Field(
            alias="maxConcurrency",
            description="Optional session parallel execution limit (default 2).",
            ge=1,
            le=8,
        ),
    ] = None
    enable_web_search: Annotated[
        bool, Field(alias="enableWebSearch", description="Allow web search in CLI runs.")
    ] = True
    enable_ui_mockups: Annotated[
        bool,
        Strict(),
        Field(
            alias="enableUiMockups",
            description="Enable inline UI mockup generation in discussion turns and final synthesis.",
        ),
    ] = False
    attached_skills: Annotated[
        tuple[str, ...], Field(alias="attachedSkills", description="Skill identifiers to attach.")
    ] = ()
    workspace_id: Annotated[
        str | None,
        Field(
            alias="workspaceId", description="Workspace scope id; required, null for no workspace."
        ),
    ]
    workspace_name: Annotated[
        str | None,
        Field(
            alias="workspaceName",
            description="Workspace display name; required, null for no workspace.",
        ),
    ]
    workspace_path: Annotated[
        str | None,
        Field(
            alias="workspacePath", description="Read-only project root; required, null for none."
        ),
    ]
    personas: Annotated[
        DiscussionRequestedPersonasSchema | None,
        Field(description="Optional per-seat or triad persona selections."),
    ] = None
    image_paths: Annotated[
        tuple[str, ...],
        Field(
            validation_alias=AliasChoices("imagePaths", "image_paths"),
            serialization_alias="imagePaths",
            description="Optional staged local raster image paths (max 4) attached to the discussion.",
        ),
    ] = ()

    @field_validator("image_paths")
    @classmethod
    def validate_create_image_paths(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Verify attached staged image paths stay inside canonical media staging with raster magic.

        Args:
            value: Candidate staged local image paths.
        Return:
            Canonical validated tuple of staged image paths.
        """
        validated = validate_staged_image_paths(raw_paths=value, label="imagePaths")
        result = tuple(validated)
        return result

    @model_validator(mode="after")
    def validate_roster_present(self) -> Self:
        """Require at least one Discussion roster representation at the HTTP schema boundary.

        Args:
            None.
        Return:
            Validated CreateDiscussionRequest carrying participants or models.
        """
        if self.models is None and self.participants is None:
            raise ValueError("CreateDiscussionRequest must supply either participants or models.")
        result = self
        return result

    def resolve_roster(self) -> DiscussionRosterDto:
        """Convert validated optional roster fields into a closed DiscussionRosterDto union.

        Args:
            None.
        Return:
            MultipartyRosterDto when participants are supplied, else LegacyModelsRosterDto.
        """
        if self.participants is not None:
            multiparty: DiscussionRosterDto = MultipartyRosterDto(
                participants=tuple(self.participants),
                legacy_models=self.models,
            )
            return multiparty
        if self.models is None:
            raise ValueError("CreateDiscussionRequest must supply either participants or models.")
        legacy: DiscussionRosterDto = LegacyModelsRosterDto(models=self.models)
        return legacy


class UpdateDiscussionRequest(ConsoleInputModel):
    """Update title, favorite state, or ADR receipt on an existing Discussion session."""

    title: Annotated[
        str | None,
        Field(description="Updated discussion title; required, null keeps the current one."),
    ]
    favorite: Annotated[
        bool | None,
        Field(description="Updated favorite pin state; required, null keeps the current one."),
    ]
    adr_receipt: Annotated[
        DiscussionAdrReceiptSchema | None,
        Field(alias="adrReceipt", description="Committed Alexandria ADR note receipt."),
    ] = None
    plan_launch: Annotated[
        RecordDiscussionPlanLaunchSchema | None,
        Field(alias="planLaunch", description="Optional plan execution launch metadata."),
    ] = None


class DiscussionInterventionRequest(ConsoleInputModel):
    """Submit a live mid-run steering intervention or post-run follow-up prompt."""

    text: Annotated[str, Field(description="Human steering or follow-up prompt.", min_length=1)]
    request_id: Annotated[
        str | None,
        Field(
            alias="requestId",
            description="Optional idempotent intervention request identifier.",
            min_length=1,
            max_length=128,
        ),
    ] = None
    kind: Annotated[
        WireDiscussionInterventionKind | None,
        Field(description="Optional intervention kind (general or premise_override)."),
    ] = None
    premise_override_mode: Annotated[
        WireDiscussionPremiseOverrideMode | None,
        Field(
            alias="premiseOverrideMode",
            description="Optional premise override boundary (after_current_phase or restart_phase_immediately).",
        ),
    ] = None
    image_paths: Annotated[
        tuple[str, ...],
        Field(
            validation_alias=AliasChoices("imagePaths", "image_paths"),
            serialization_alias="imagePaths",
            description="Optional staged local raster image paths (max 4) attached to this intervention.",
        ),
    ] = ()

    @field_validator("image_paths")
    @classmethod
    def validate_intervention_image_paths(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Verify attached staged image paths stay inside canonical media staging with raster magic.

        Args:
            value: Candidate staged local image paths.
        Return:
            Canonical validated tuple of staged image paths.
        """
        validated = validate_staged_image_paths(raw_paths=value, label="imagePaths")
        result = tuple(validated)
        return result
