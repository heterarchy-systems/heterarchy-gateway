"""Strict schemas for Discussion Arena .toml persona registry CRUD routes."""

from typing import Annotated

from pydantic import Field, Strict

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.types.console_discussion_types import (
    WireDiscussionPackSeatKey,
    WireDiscussionPersonaRoleScope,
    WireDiscussionRound1Mode,
    WireDiscussionSeatProvider,
)
from app.shared.base_schema import StrictSchemaModel


class DiscussionTriadPersonaSeats(StrictSchemaModel):
    """Seat-specific instructions or persona references bundled inside a triad or pack persona."""

    a: Annotated[
        str,
        Field(description="Persona instructions assigned to Participant A.", min_length=1),
    ]
    moderator: Annotated[
        str,
        Field(description="Persona instructions assigned to Moderator.", min_length=1),
    ]
    b: Annotated[
        str,
        Field(description="Persona instructions assigned to Participant B.", min_length=1),
    ]
    c: Annotated[
        str | None,
        Field(
            description="Optional persona instructions or reference assigned to Participant C.",
            min_length=1,
        ),
    ]
    d: Annotated[
        str | None,
        Field(
            description="Optional persona instructions or reference assigned to Participant D.",
            min_length=1,
        ),
    ]
    e: Annotated[
        str | None,
        Field(
            description="Optional persona instructions or reference assigned to Participant E.",
            min_length=1,
        ),
    ]
    extra_debaters: Annotated[
        list[str],
        Field(
            alias="extraDebaters",
            description="Optional additional debater persona IDs for multi-debater packs.",
            max_length=6,
        ),
    ]


class DiscussionPackDefaults(StrictSchemaModel):
    """Optional room-level defaults bundled with a triad or pack persona."""

    moderator_prompt_id: Annotated[
        str | None,
        Field(
            alias="moderatorPromptId",
            description="Optional default Moderator facilitation protocol ID.",
            min_length=1,
            max_length=64,
        ),
    ]
    max_rounds: Annotated[
        int | None,
        Field(
            alias="maxRounds",
            description="Optional default maximum deliberation rounds (2..=6).",
            ge=2,
            le=6,
        ),
    ]
    enable_web_search: Annotated[
        bool | None,
        Field(
            alias="enableWebSearch",
            description="Optional default web search flag for the pack.",
        ),
    ]
    round1_mode: Annotated[
        WireDiscussionRound1Mode | None,
        Field(
            alias="round1Mode",
            description=(
                "Optional default Round 1 execution mode ('parallel' or 'sequential') "
                "for 4-to-6-seat Roundtable packs."
            ),
        ),
    ]


class DiscussionPackSeatConfig(StrictSchemaModel):
    """Optional per-seat model, profile, skill, and assistant preset inside a pack."""

    seat: Annotated[
        WireDiscussionPackSeatKey,
        Field(description="Target seat key (moderator, a, b, c, d, e, or extra_0..extra_5)."),
    ]
    persona_id: Annotated[
        str | None,
        Field(
            alias="personaId",
            description="Optional persona ID matching the corresponding [seats] entry.",
            min_length=1,
            max_length=128,
        ),
    ]
    profile_id: Annotated[
        str | None,
        Field(
            alias="profileId",
            description="Optional AgentProfile ID or stable name bound to this seat.",
            min_length=1,
            max_length=128,
        ),
    ]
    provider: Annotated[
        WireDiscussionSeatProvider | None,
        Field(description="Optional CLI provider hint (codex, agy, or claude) for modelId."),
    ]
    model_id: Annotated[
        str | None,
        Field(
            alias="modelId",
            description="Optional active CLI model identifier bound to this seat.",
            min_length=1,
            max_length=128,
        ),
    ]
    effect: Annotated[
        str | None,
        Field(
            description="Optional reasoning effort token for modelId.",
            min_length=1,
            max_length=64,
        ),
    ]
    attached_skills: Annotated[
        list[str],
        Field(
            alias="attachedSkills",
            description="Optional per-seat attached skill identifiers.",
            max_length=16,
        ),
    ]
    assistant_count: Annotated[
        int | None,
        Field(
            alias="assistantCount",
            description="Optional backstage assistant count (0..=3; 0/null for moderator).",
            ge=0,
            le=3,
        ),
    ]
    assistant_provider: Annotated[
        WireDiscussionSeatProvider | None,
        Field(
            alias="assistantProvider",
            description="Optional CLI provider for backstage assistant runs.",
        ),
    ]
    assistant_model_id: Annotated[
        str | None,
        Field(
            alias="assistantModelId",
            description="Optional allowed backstage assistant model identifier.",
            min_length=1,
            max_length=128,
        ),
    ]
    assistant_effect: Annotated[
        str | None,
        Field(
            alias="assistantEffect",
            description="Optional reasoning effort token for backstage assistant runs.",
            min_length=1,
            max_length=64,
        ),
    ]
    assistant_skills: Annotated[
        list[str],
        Field(
            alias="assistantSkills",
            description="Optional assistant-only attached skill identifiers.",
            max_length=16,
        ),
    ]


class DiscussionPersonaItem(StrictSchemaModel):
    """One built-in or user-registered Discussion Arena persona definition."""

    persona_id: Annotated[
        str, Field(alias="personaId", description="Unique persona identifier slug.", min_length=1)
    ]
    display_name: Annotated[
        str, Field(alias="displayName", description="Localized persona display name.", min_length=1)
    ]
    description: Annotated[str, Field(description="Concise persona summary.")]
    role_scope: Annotated[
        WireDiscussionPersonaRoleScope,
        Field(alias="roleScope", description="Eligible Discussion seat scope."),
    ]
    categories: Annotated[
        list[str],
        Field(description="Domain categories assigned to this persona."),
    ]
    instructions: Annotated[
        str,
        Field(description="Persona system instructions (empty or overview text for triad packs)."),
    ]
    seats: Annotated[
        DiscussionTriadPersonaSeats | None,
        Field(
            description="Per-seat instructions or persona references when roleScope is triad or pack."
        ),
    ]
    default_profile: Annotated[
        str | None,
        Field(
            alias="defaultProfile",
            description="Optional default AgentProfile ID or stable name bound to this persona.",
        ),
    ]
    default_provider: Annotated[
        WireDiscussionSeatProvider | None,
        Field(
            alias="defaultProvider",
            description="Optional default CLI provider hint (codex, agy, or claude) for defaultModel.",
        ),
    ]
    default_model: Annotated[
        str | None,
        Field(
            alias="defaultModel",
            description="Optional default active CLI model identifier bound to this persona.",
        ),
    ]
    default_effect: Annotated[
        str | None,
        Field(
            alias="defaultEffect",
            description="Optional default reasoning effort token for defaultModel.",
        ),
    ]
    pack_defaults: Annotated[
        DiscussionPackDefaults | None,
        Field(
            alias="packDefaults",
            description="Optional pack-level room defaults when roleScope is triad or pack.",
        ),
    ]
    seat_configs: Annotated[
        list[DiscussionPackSeatConfig],
        Field(
            alias="seatConfigs",
            description="Optional per-seat model, skill, and assistant presets for packs.",
            max_length=9,
        ),
    ]
    built_in: Annotated[
        bool, Field(alias="builtIn", description="True for non-deletable built-in personas.")
    ]
    updated_at_ms: Annotated[
        int, Field(alias="updatedAtMs", description="Last update epoch milliseconds.", ge=0)
    ]


class DiscussionPersonaListResponse(StrictSchemaModel):
    """Response returned by GET /diagnostics/console/discussion/personas."""

    personas: Annotated[
        list[DiscussionPersonaItem],
        Field(description="Registered built-in and custom TOML Discussion personas."),
    ]


class UpsertDiscussionPersonaRequest(ConsoleInputModel):
    """Create or update a custom .toml Discussion persona via Orchestration."""

    file_name: Annotated[
        str | None,
        Field(
            alias="fileName",
            description="Target .toml filename hint; required, null for no hint.",
            max_length=160,
        ),
    ]
    toml_content: Annotated[
        str,
        Field(
            alias="tomlContent",
            description="Raw TOML persona definition text.",
            min_length=1,
            max_length=65_536,
        ),
    ]
    overwrite: Annotated[
        bool,
        Strict(),
        Field(description="Allow atomic in-place overwrite of an existing custom persona or pack."),
    ] = False


class DiscussionPersonaDeleteResponse(StrictSchemaModel):
    """Response returned by DELETE /diagnostics/console/discussion/personas/{persona_id}."""

    persona_id: Annotated[
        str, Field(alias="personaId", description="Deleted persona identifier.", min_length=1)
    ]
    deleted: Annotated[bool, Field(description="True when the custom .toml persona was deleted.")]


class ModeratorSystemPromptItem(StrictSchemaModel):
    """One built-in or user-registered Moderator-only discussion facilitation protocol."""

    prompt_id: Annotated[
        str, Field(alias="promptId", description="Unique moderator prompt slug.", min_length=1)
    ]
    display_name: Annotated[
        str,
        Field(alias="displayName", description="Localized protocol display name.", min_length=1),
    ]
    description: Annotated[str, Field(description="Concise protocol summary.")]
    protocol_kind: Annotated[
        str,
        Field(
            alias="protocolKind",
            description="Facilitation protocol family (inquiry, comparison, ideation, custom).",
            min_length=1,
        ),
    ]
    instructions: Annotated[
        str,
        Field(description="Moderator system prompt instructions text.", min_length=1),
    ]
    built_in: Annotated[
        bool,
        Field(alias="builtIn", description="True for non-deletable built-in protocol presets."),
    ]
    sha256: Annotated[
        str, Field(description="SHA-256 hex digest of protocol instructions.", min_length=1)
    ]
    updated_at_ms: Annotated[
        int, Field(alias="updatedAtMs", description="Last update epoch milliseconds.", ge=0)
    ]


class ModeratorSystemPromptListResponse(StrictSchemaModel):
    """Response returned by GET /diagnostics/console/discussion/moderator-prompts."""

    prompts: Annotated[
        list[ModeratorSystemPromptItem],
        Field(description="Registered built-in and custom Moderator system prompt protocols."),
    ]


class UpsertModeratorSystemPromptRequest(ConsoleInputModel):
    """Create or update a custom Moderator system prompt protocol via Orchestration."""

    prompt_id: Annotated[
        str | None,
        Field(
            alias="promptId",
            description="Custom protocol identifier slug; required, null when none is chosen.",
            max_length=64,
        ),
    ]
    display_name: Annotated[
        str,
        Field(
            alias="displayName",
            description="Display name for the moderator system prompt.",
            min_length=1,
            max_length=120,
        ),
    ]
    description: Annotated[
        str,
        Field(description="Concise protocol summary.", max_length=400),
    ] = ""
    protocol_kind: Annotated[
        str | None,
        Field(
            alias="protocolKind",
            description="Protocol family tag; required, null for none.",
            max_length=64,
        ),
    ]
    instructions: Annotated[
        str,
        Field(
            description="Moderator facilitation protocol instructions body.",
            min_length=1,
            max_length=32_000,
        ),
    ]


class ModeratorSystemPromptDeleteResponse(StrictSchemaModel):
    """Response returned by DELETE /diagnostics/console/discussion/moderator-prompts/{prompt_id}."""

    prompt_id: Annotated[
        str,
        Field(alias="promptId", description="Deleted moderator prompt identifier.", min_length=1),
    ]
    deleted: Annotated[bool, Field(description="True when the custom protocol was deleted.")]
