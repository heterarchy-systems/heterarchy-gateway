"""Strict schemas for Orchestration-owned Discussion Arena harness templates."""

from typing import Annotated

from pydantic import Field

from app.console.schema.types.console_discussion_types import WireDiscussionRole
from app.shared.base_schema import StrictSchemaModel


class DiscussionHarnessPresetSummary(StrictSchemaModel):
    """Summary metadata for one Orchestration Discussion harness preset."""

    id: Annotated[str, Field(description="Preset identifier slug.", min_length=1)]
    display_name: Annotated[
        str, Field(alias="displayName", description="Localized preset label.", min_length=1)
    ]
    description: Annotated[str, Field(description="Summary of the preset structure.", min_length=1)]
    default_max_rounds: Annotated[
        int, Field(alias="defaultMaxRounds", description="Default max rounds for preset.", ge=2)
    ]


class DiscussionSystemHarness(StrictSchemaModel):
    """System-level preamble, untrusted input boundary, citation, and steering directives."""

    participant_preamble: Annotated[
        str,
        Field(
            alias="participantPreamble",
            description="Read-only evidence-based participant rule.",
            min_length=1,
        ),
    ]
    untrusted_turns_guard: Annotated[
        str,
        Field(
            alias="untrustedTurnsGuard",
            description="Untrusted prior turns and human intervention rule.",
            min_length=1,
        ),
    ]
    citation_harness: Annotated[
        str,
        Field(
            alias="citationHarness",
            description="Markdown citation and anti-fabrication directive.",
            min_length=1,
        ),
    ]
    injected_steering_prefix: Annotated[
        str,
        Field(
            alias="injectedSteeringPrefix",
            description="Steering directive prepended to injected moderator step.",
            min_length=1,
        ),
    ]
    debater_constitution: Annotated[
        str,
        Field(
            alias="debaterConstitution",
            description="Deliberation constitution injected for debater seats A through E.",
        ),
    ]
    moderator_constitution: Annotated[
        str,
        Field(
            alias="moderatorConstitution",
            description="Neutrality and steering constitution injected for the solo Moderator seat.",
        ),
    ]
    assistant_constitution: Annotated[
        str,
        Field(
            alias="assistantConstitution",
            description="Backstage scouting constitution for silent assistants and owning debaters.",
        ),
    ]


class DiscussionConvergenceGateHarness(StrictSchemaModel):
    """Moderator convergence gate tags and instruction templates."""

    concluded_tag: Annotated[
        str, Field(alias="concludedTag", description="Convergence marker token.", min_length=1)
    ]
    continue_tag: Annotated[
        str, Field(alias="continueTag", description="Continuation marker token.", min_length=1)
    ]
    gate_instruction_template: Annotated[
        str,
        Field(
            alias="gateInstructionTemplate",
            description="Gate prompt template with round placeholders.",
            min_length=1,
        ),
    ]
    final_synthesis_instruction: Annotated[
        str,
        Field(
            alias="finalSynthesisInstruction",
            description="Final round concluding prompt.",
            min_length=1,
        ),
    ]


class DiscussionSteeringStep(StrictSchemaModel):
    """Moderator steering step inserted upon mid-discussion human intervention."""

    role: Annotated[WireDiscussionRole, Field(description="Participant role token.")]
    short_label: Annotated[
        str, Field(alias="shortLabel", description="Compact dial badge label.", min_length=1)
    ]
    title: Annotated[str, Field(description="Step card header title.", min_length=1)]
    instruction: Annotated[str, Field(description="Moderator steering instruction.", min_length=1)]


class DiscussionInitialStepTemplate(StrictSchemaModel):
    """One declarative baseline step in initial Discussion Arena turns."""

    step_index: Annotated[
        int, Field(alias="stepIndex", description="Zero-based initial step index.", ge=0)
    ]
    round: Annotated[int, Field(description="One-based discussion round number.", ge=1)]
    role: Annotated[WireDiscussionRole, Field(description="Participant role token.")]
    opening: Annotated[bool, Field(description="True for opening blind-thesis turn.")]
    convergence_gate: Annotated[
        bool, Field(alias="convergenceGate", description="True for moderator gate step.")
    ]
    blind_parallel: Annotated[
        bool,
        Field(
            alias="blindParallel",
            description="True when Round 1 steps execute concurrently without seeing each other.",
        ),
    ]
    short_label: Annotated[
        str, Field(alias="shortLabel", description="Compact dial label.", min_length=1)
    ]
    title: Annotated[str, Field(description="Turn header title.", min_length=1)]
    instruction: Annotated[str, Field(description="Step instruction text.", min_length=1)]


class DiscussionAdaptiveStepTemplate(StrictSchemaModel):
    """Template for one step in an extended adaptive round."""

    role: Annotated[WireDiscussionRole, Field(description="Participant role token.")]
    convergence_gate: Annotated[
        bool, Field(alias="convergenceGate", description="True when extendable gate step.")
    ]
    short_label: Annotated[
        str, Field(alias="shortLabel", description="Short label template.", min_length=1)
    ]
    title: Annotated[str, Field(description="Step title template.", min_length=1)]
    final_short_label: Annotated[
        str | None,
        Field(alias="finalShortLabel", description="Override short label on final round."),
    ]
    final_title: Annotated[
        str | None, Field(alias="finalTitle", description="Override title on final round.")
    ]
    instruction: Annotated[str, Field(description="Step instruction template.", min_length=1)]


class DiscussionFollowupStepTemplate(StrictSchemaModel):
    """One declarative step in a human post-conclusion follow-up round."""

    role: Annotated[WireDiscussionRole, Field(description="Participant role token.")]
    convergence_gate: Annotated[
        bool, Field(alias="convergenceGate", description="True when gate step.")
    ]
    short_label: Annotated[
        str, Field(alias="shortLabel", description="Compact dial label.", min_length=1)
    ]
    title: Annotated[str, Field(description="Turn header title.", min_length=1)]
    instruction: Annotated[str, Field(description="Step instruction text.", min_length=1)]


class DiscussionContextBudgetPresetSchema(StrictSchemaModel):
    """Authoritative prompt and skill token/byte limits for one Discussion context preset."""

    prompt_tokens: Annotated[
        int,
        Field(
            alias="promptTokens",
            description="Maximum prompt token budget for this context preset.",
            ge=1,
        ),
    ]
    prompt_bytes: Annotated[
        int,
        Field(
            alias="promptBytes",
            description="Maximum prompt UTF-8 byte budget for this context preset.",
            ge=1,
        ),
    ]
    per_seat_skill_tokens: Annotated[
        int,
        Field(
            alias="perSeatSkillTokens",
            description="Maximum attached skill token budget per participant seat.",
            ge=1,
        ),
    ]
    session_unique_skill_tokens: Annotated[
        int,
        Field(
            alias="sessionUniqueSkillTokens",
            description="Maximum unique attached skill token budget across one session.",
            ge=1,
        ),
    ]


class DiscussionHarnessContextBudgetsSchema(StrictSchemaModel):
    """Authoritative context preset budgets and global skill limits served by Orchestration."""

    standard: Annotated[
        DiscussionContextBudgetPresetSchema,
        Field(description="Budget limits for the standard context preset."),
    ]
    deep: Annotated[
        DiscussionContextBudgetPresetSchema,
        Field(description="Budget limits for the deep context preset."),
    ]
    per_skill_cap_tokens: Annotated[
        int,
        Field(
            alias="perSkillCapTokens",
            description="Maximum instruction token budget for one attached skill.",
            ge=1,
        ),
    ]
    max_attached_skills: Annotated[
        int,
        Field(
            alias="maxAttachedSkills",
            description="Maximum number of skills attachable to a discussion session.",
            ge=1,
        ),
    ]


class DiscussionHarnessResponse(StrictSchemaModel):
    """Complete externalized Discussion Arena harness template payload from Orchestration."""

    schema_version: Annotated[
        int, Field(alias="schemaVersion", description="Harness schema version.", ge=1)
    ]
    harness_id: Annotated[
        str, Field(alias="harnessId", description="Harness identifier.", min_length=1)
    ]
    version: Annotated[str, Field(description="Semantic harness config version.", min_length=1)]
    active_preset_id: Annotated[
        str, Field(alias="activePresetId", description="Selected preset slug.", min_length=1)
    ]
    presets: Annotated[
        list[DiscussionHarnessPresetSummary],
        Field(description="Available presets declared in TOML.", min_length=1),
    ]
    default_max_rounds: Annotated[
        int, Field(alias="defaultMaxRounds", description="Default max rounds.", ge=2)
    ]
    system: Annotated[DiscussionSystemHarness, Field(description="System prompt directives.")]
    convergence_gate: Annotated[
        DiscussionConvergenceGateHarness,
        Field(alias="convergenceGate", description="Convergence gate templates."),
    ]
    initial_steps: Annotated[
        list[DiscussionInitialStepTemplate],
        Field(alias="initialSteps", description="Ordered initial steps.", min_length=1),
    ]
    adaptive_round_steps: Annotated[
        list[DiscussionAdaptiveStepTemplate],
        Field(alias="adaptiveRoundSteps", description="Ordered adaptive steps.", min_length=1),
    ]
    human_followup_steps: Annotated[
        list[DiscussionFollowupStepTemplate],
        Field(alias="humanFollowupSteps", description="Ordered followup steps.", min_length=1),
    ]
    injected_steering_step: Annotated[
        DiscussionSteeringStep,
        Field(alias="injectedSteeringStep", description="Mid-run moderator steering template."),
    ]
    context_budgets: Annotated[
        DiscussionHarnessContextBudgetsSchema | None,
        Field(
            alias="contextBudgets",
            description=(
                "Authoritative context budget limits served by Orchestration, or null for older "
                "Orchestration daemons."
            ),
        ),
    ]
