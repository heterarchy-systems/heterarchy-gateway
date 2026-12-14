"""Strict schemas for the Orchestration-owned Console model catalog contract."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, model_validator

from app.console.schema.model_catalog.console_model_catalog_invariants import (
    MAX_ALLOWED_AUTO_SWITCHES_PER_TURN,
    MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS,
    validate_assistant_pool,
    validate_catalog_failover_policy,
    validate_catalog_lanes,
    validate_catalog_model_references,
    validate_effect_runner_efforts,
    validate_effect_titles,
    validate_fallback_chain_entries,
    validate_model_effect_references,
    validate_model_effects,
    validate_model_fallback_graphs,
    validate_multi_effect_model_id,
    validate_unique_model_ids,
)
from app.console.schema.model_catalog.console_model_catalog_lane_schema import (
    TaskLaneRoutingSpecSchema,
)
from app.console.schema.types.console_model_catalog_types import WireModelCatalogProvider
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.wire_scalar_types import fill_optional_wire_keys, require_non_blank_str
from app.shared.utils.model_policy import require_active_model

_OPTIONAL_WAVE1_ROLE_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("RESEARCHER", None),
    ("REVIEWER", None),
    ("SYNTHESIZER", None),
)
_OPTIONAL_MODEL_SPEC_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("fallbackChain", None),
    ("minSwitchCooldownSeconds", None),
)
_OPTIONAL_CATALOG_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("defaultSwitchCooldownSeconds", None),
    ("maxSwitchCooldownSeconds", None),
    ("maxAutoSwitchesPerTurn", None),
    ("lanes", None),
)


def _validate_optional_role_effects(*, effects: ModelRecommendedEffectsSchema) -> None:
    """Validate optional Wave 1 role recommended effect entries when supplied.

    Args:
        effects: ModelRecommendedEffectsSchema containing optional Wave 1 role entries.
    Return:
        None.
    """
    optional_pairs: tuple[tuple[str, str | None], ...] = (
        ("RESEARCHER", effects.researcher),
        ("REVIEWER", effects.reviewer),
        ("SYNTHESIZER", effects.synthesizer),
    )
    for role_name, value in optional_pairs:
        if value is not None:
            require_non_blank_str(value=value, label=f"recommendedEffects.{role_name}")


class ModelRoleAffinitySchema(StrictSchemaModel):
    """Numeric role affinity scores (0..=100) using exact SCREAMING_SNAKE_CASE wire keys."""

    coordinator: Annotated[
        int, Field(alias="COORDINATOR", ge=0, le=100, description="Coordinator affinity (0..=100).")
    ]
    leader_candidate: Annotated[
        int, Field(alias="LEADER_CANDIDATE", ge=0, le=100, description="Leader affinity (0..=100).")
    ]
    worker: Annotated[
        int, Field(alias="WORKER", ge=0, le=100, description="Worker role affinity (0..=100).")
    ]
    verifier: Annotated[
        int, Field(alias="VERIFIER", ge=0, le=100, description="Verifier role affinity (0..=100).")
    ]
    researcher: Annotated[
        int | None,
        Field(alias="RESEARCHER", ge=0, le=100, description="Researcher affinity (0..=100)."),
    ]
    reviewer: Annotated[
        int | None,
        Field(alias="REVIEWER", ge=0, le=100, description="Reviewer affinity (0..=100)."),
    ]
    synthesizer: Annotated[
        int | None,
        Field(alias="SYNTHESIZER", ge=0, le=100, description="Synthesizer affinity (0..=100)."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_roles(cls, value: JsonValue) -> JsonValue:
        """Populate omitted Wave 1 role affinity keys with None for 4-role compatibility.

        Args:
            value: Unvalidated role-affinity JSON object.
        Return:
            Normalized role-affinity payload ready for strict validation.
        """
        result = fill_optional_wire_keys(
            value=value,
            defaults=_OPTIONAL_WAVE1_ROLE_KEYS,
        )
        return result


class ModelRecommendedEffectsSchema(StrictSchemaModel):
    """Per-role recommended reasoning effects using exact SCREAMING_SNAKE_CASE wire keys."""

    coordinator: Annotated[
        str, Field(alias="COORDINATOR", min_length=1, max_length=64, description="Coordinator.")
    ]
    leader_candidate: Annotated[
        str,
        Field(alias="LEADER_CANDIDATE", min_length=1, max_length=64, description="Leader."),
    ]
    worker: Annotated[
        str, Field(alias="WORKER", min_length=1, max_length=64, description="Worker effect.")
    ]
    verifier: Annotated[
        str, Field(alias="VERIFIER", min_length=1, max_length=64, description="Verifier effect.")
    ]
    researcher: Annotated[
        str | None,
        Field(alias="RESEARCHER", min_length=1, max_length=64, description="Researcher effect."),
    ]
    reviewer: Annotated[
        str | None,
        Field(alias="REVIEWER", min_length=1, max_length=64, description="Reviewer effect."),
    ]
    synthesizer: Annotated[
        str | None,
        Field(alias="SYNTHESIZER", min_length=1, max_length=64, description="Synthesizer effect."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_roles(cls, value: JsonValue) -> JsonValue:
        """Populate omitted Wave 1 recommended effect keys with None for 4-role compatibility.

        Args:
            value: Unvalidated recommended-effects JSON object.
        Return:
            Normalized recommended-effects payload ready for strict validation.
        """
        result = fill_optional_wire_keys(
            value=value,
            defaults=_OPTIONAL_WAVE1_ROLE_KEYS,
        )
        return result

    @model_validator(mode="after")
    def validate_non_blank_effects(self) -> Self:
        """Ensure all supplied recommended role effect strings are non-blank.

        Args:
            None.
        Return:
            Validated ModelRecommendedEffectsSchema instance.
        """
        require_non_blank_str(value=self.coordinator, label="recommendedEffects.COORDINATOR")
        require_non_blank_str(
            value=self.leader_candidate, label="recommendedEffects.LEADER_CANDIDATE"
        )
        require_non_blank_str(value=self.worker, label="recommendedEffects.WORKER")
        require_non_blank_str(value=self.verifier, label="recommendedEffects.VERIFIER")
        _validate_optional_role_effects(effects=self)
        result = self
        return result

    def role_pairs(self) -> tuple[tuple[str, str | None], ...]:
        """Return ordered ``(SCREAMING_SNAKE_ROLE, optional_effect)`` pairs.

        Args:
            None.
        Return:
            Ordered 7-role tuple of recommended effect pairs.
        """
        result: tuple[tuple[str, str | None], ...] = (
            ("COORDINATOR", self.coordinator),
            ("LEADER_CANDIDATE", self.leader_candidate),
            ("WORKER", self.worker),
            ("VERIFIER", self.verifier),
            ("RESEARCHER", self.researcher),
            ("REVIEWER", self.reviewer),
            ("SYNTHESIZER", self.synthesizer),
        )
        return result


class DiscussionSeatDefaultsSchema(StrictSchemaModel):
    """Authoritative default model identifiers for Discussion Arena seats."""

    a: Annotated[
        str, Field(min_length=1, max_length=128, description="Default model ID for seat A.")
    ]
    moderator: Annotated[
        str, Field(min_length=1, max_length=128, description="Default model ID for Moderator.")
    ]
    b: Annotated[
        str, Field(min_length=1, max_length=128, description="Default model ID for seat B.")
    ]

    @model_validator(mode="after")
    def validate_non_blank_defaults(self) -> Self:
        """Ensure all three default seat model identifiers are non-blank.

        Args:
            None.
        Return:
            Validated DiscussionSeatDefaultsSchema instance.
        """
        require_non_blank_str(value=self.a, label="discussionSeatDefaults.a")
        require_non_blank_str(value=self.moderator, label="discussionSeatDefaults.moderator")
        require_non_blank_str(value=self.b, label="discussionSeatDefaults.b")
        result = self
        return result


class BenchmarkModelSpecSchema(StrictSchemaModel):
    """Authoritative benchmark specification for one active model in the catalog."""

    id: Annotated[str, Field(min_length=1, max_length=128, description="Canonical model ID.")]
    provider: Annotated[
        WireModelCatalogProvider, Field(description="CLI provider ('codex', 'agy', or 'claude').")
    ]
    display_name: Annotated[
        str, Field(alias="displayName", min_length=1, max_length=160, description="Display label.")
    ]
    supports_fast_mode: Annotated[
        bool,
        Field(alias="supportsFastMode", description="Whether fast execution mode is supported."),
    ]
    strength_label: Annotated[
        str,
        Field(
            alias="strengthLabel", min_length=1, max_length=160, description="Short strength label."
        ),
    ]
    effects: Annotated[
        list[str], Field(min_length=1, max_length=16, description="Unique supported effect slugs.")
    ]
    default_effect: Annotated[
        str,
        Field(
            alias="defaultEffect", min_length=1, max_length=64, description="Default effect slug."
        ),
    ]
    role_affinity: Annotated[
        ModelRoleAffinitySchema,
        Field(alias="roleAffinity", description="Per-role affinity weights (0..=100)."),
    ]
    recommended_effects: Annotated[
        ModelRecommendedEffectsSchema,
        Field(alias="recommendedEffects", description="Per-role recommended reasoning effects."),
    ]
    fallback_chain: Annotated[
        list[str] | None,
        Field(
            alias="fallbackChain",
            max_length=128,
            description="Optional ordered failover model chain for this model.",
        ),
    ]
    min_switch_cooldown_seconds: Annotated[
        int | None,
        Field(
            alias="minSwitchCooldownSeconds",
            ge=1,
            le=MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS,
            description="Optional minimum switch cooldown override in seconds.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_model_fields(cls, value: JsonValue) -> JsonValue:
        """Populate omitted optional model failover keys with None for backward compatibility.

        Args:
            value: Unvalidated benchmark model specification JSON object.
        Return:
            Normalized model specification payload.
        """
        result = fill_optional_wire_keys(
            value=value,
            defaults=_OPTIONAL_MODEL_SPEC_KEYS,
        )
        return result

    @model_validator(mode="after")
    def validate_model_spec(self) -> Self:
        """Enforce active model policy, effect membership, and canonical multi-effect IDs.

        Args:
            None.
        Return:
            Validated BenchmarkModelSpecSchema instance.
        """
        require_non_blank_str(value=self.id, label="model.id")
        require_non_blank_str(value=self.display_name, label="model.displayName")
        require_non_blank_str(value=self.strength_label, label="model.strengthLabel")
        require_non_blank_str(value=self.default_effect, label="model.defaultEffect")
        require_active_model(model=self.id, label="model.id")
        effect_set = validate_model_effects(model_id=self.id, effects=self.effects)
        validate_model_effect_references(
            model_id=self.id,
            effects=effect_set,
            default_effect=self.default_effect,
            role_pairs=self.recommended_effects.role_pairs(),
        )
        validate_multi_effect_model_id(
            model_id=self.id,
            provider=CliEngineEnum(self.provider),
            effect_count=len(self.effects),
        )
        validate_fallback_chain_entries(
            ids=self.fallback_chain,
            label=f"model '{self.id}' fallbackChain",
        )
        result = self
        return result


class ModelCatalogResponse(StrictSchemaModel):
    """Authoritative Console BFF model catalog response mirrored from Orchestration SSOT."""

    schema_version: Annotated[
        int,
        Field(alias="schemaVersion", ge=1, le=1, description="Catalog wire schema version (1)."),
    ]
    catalog_version: Annotated[
        str,
        Field(alias="catalogVersion", min_length=1, max_length=64, description="Catalog revision."),
    ]
    default_model_id: Annotated[
        str,
        Field(
            alias="defaultModelId", min_length=1, max_length=128, description="Default model ID."
        ),
    ]
    default_discussion_assistant_model_id: Annotated[
        str,
        Field(
            alias="defaultDiscussionAssistantModelId",
            min_length=1,
            max_length=128,
            description="Default Discussion assistant model ID.",
        ),
    ]
    discussion_assistant_model_ids: Annotated[
        list[str],
        Field(
            alias="discussionAssistantModelIds",
            min_length=1,
            max_length=32,
            description="Ordered Discussion assistant pool model IDs.",
        ),
    ]
    discussion_seat_defaults: Annotated[
        DiscussionSeatDefaultsSchema,
        Field(
            alias="discussionSeatDefaults", description="Default seat model IDs (a/moderator/b)."
        ),
    ]
    effect_titles: Annotated[
        dict[str, str],
        Field(alias="effectTitles", min_length=1, description="Effect slug display titles."),
    ]
    effect_runner_efforts: Annotated[
        dict[str, str],
        Field(
            alias="effectRunnerEfforts",
            min_length=1,
            description="Mapping from catalog effect slug to native CLI runner effort token.",
        ),
    ]
    default_switch_cooldown_seconds: Annotated[
        int | None,
        Field(
            alias="defaultSwitchCooldownSeconds",
            ge=1,
            le=MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS,
            description="Optional baseline failover switch cooldown in seconds.",
        ),
    ]
    max_switch_cooldown_seconds: Annotated[
        int | None,
        Field(
            alias="maxSwitchCooldownSeconds",
            ge=1,
            le=MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS,
            description="Optional upper bound on failover backoff cooldown in seconds.",
        ),
    ]
    max_auto_switches_per_turn: Annotated[
        int | None,
        Field(
            alias="maxAutoSwitchesPerTurn",
            ge=1,
            le=MAX_ALLOWED_AUTO_SWITCHES_PER_TURN,
            description="Optional per-turn automatic switch anti-flapping limit.",
        ),
    ]
    lanes: Annotated[
        dict[str, TaskLaneRoutingSpecSchema] | None,
        Field(description="Optional specialist task-lane routing specifications keyed by laneId."),
    ]
    models: Annotated[
        list[BenchmarkModelSpecSchema],
        Field(min_length=1, max_length=128, description="Ordered active benchmark models."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_catalog_fields(cls, value: JsonValue) -> JsonValue:
        """Populate omitted Wave 1 catalog failover and lane fields with None.

        Args:
            value: Unvalidated model catalog JSON payload from Orchestration.
        Return:
            Normalized catalog payload ready for strict schema validation.
        """
        result = fill_optional_wire_keys(
            value=value,
            defaults=_OPTIONAL_CATALOG_KEYS,
        )
        return result

    @model_validator(mode="after")
    def validate_catalog_invariants(self) -> Self:
        """Enforce unique model IDs, valid default/assistant references, and effect title coverage.

        Args:
            None.
        Return:
            Validated ModelCatalogResponse instance.
        """
        require_non_blank_str(value=self.catalog_version, label="catalogVersion")
        model_ids = validate_unique_model_ids(ordered_ids=[model.id for model in self.models])
        models_effects_by_id = {model.id: set(model.effects) for model in self.models}
        validate_catalog_model_references(
            model_ids=model_ids,
            default_model_id=self.default_model_id,
            default_assistant_id=self.default_discussion_assistant_model_id,
            assistant_ids=self.discussion_assistant_model_ids,
            seat_pairs=(
                ("discussionSeatDefaults.a", self.discussion_seat_defaults.a),
                ("discussionSeatDefaults.moderator", self.discussion_seat_defaults.moderator),
                ("discussionSeatDefaults.b", self.discussion_seat_defaults.b),
            ),
        )
        validate_assistant_pool(
            default_assistant_id=self.default_discussion_assistant_model_id,
            assistant_ids=self.discussion_assistant_model_ids,
        )
        validate_effect_titles(
            models_effects_by_id=models_effects_by_id,
            effect_titles=self.effect_titles,
        )
        validate_effect_runner_efforts(
            effect_titles=self.effect_titles,
            effect_runner_efforts=self.effect_runner_efforts,
        )
        validate_model_fallback_graphs(
            model_fallbacks=tuple((model.id, model.fallback_chain) for model in self.models),
            model_ids=model_ids,
        )
        validate_catalog_failover_policy(
            default_cooldown=self.default_switch_cooldown_seconds,
            max_cooldown=self.max_switch_cooldown_seconds,
            max_switches=self.max_auto_switches_per_turn,
        )
        validate_catalog_lanes(
            lanes={key: spec.to_validation_input() for key, spec in self.lanes.items()}
            if self.lanes is not None
            else None,
            models_effects_by_id=models_effects_by_id,
        )
        result = self
        return result
