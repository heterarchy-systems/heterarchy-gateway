"""Strict schemas for Discussion Arena .toml persona registry CRUD routes."""

from typing import Annotated

from pydantic import Field

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.types.console_discussion_types import WireDiscussionPersonaRoleScope
from app.shared.base_schema import StrictSchemaModel


class DiscussionTriadPersonaSeats(StrictSchemaModel):
    """Seat-specific instructions bundled inside a triad persona pack."""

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
        Field(description="Per-seat instructions when roleScope is triad."),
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
            description="Optional target .toml filename hint.",
            max_length=160,
        ),
    ] = None
    toml_content: Annotated[
        str,
        Field(
            alias="tomlContent",
            description="Raw TOML persona definition text.",
            min_length=1,
            max_length=65_536,
        ),
    ]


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
            description="Optional custom protocol identifier slug.",
            max_length=64,
        ),
    ] = None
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
            description="Optional protocol family tag.",
            max_length=64,
        ),
    ] = None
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
