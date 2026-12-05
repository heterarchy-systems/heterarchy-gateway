"""Strict schemas for the Orchestration-owned Console model catalog contract."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app.console.schema.types.console_model_catalog_types import WireModelCatalogProvider
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.wire_scalar_types import require_non_blank_str
from app.shared.utils.model_policy import (
    NATIVE_RUNNER_EFFORTS,
    is_valid_effect_key,
    require_active_model,
)

_BAKED_EFFORT_SUFFIXES: tuple[str, ...] = ("-low", "-medium", "-high", "-xhigh", "-max", "-extra")
_MULTI_EFFECT_BASE_PROVIDERS: frozenset[CliEngineEnum] = frozenset(
    {CliEngineEnum.AGY, CliEngineEnum.CLAUDE}
)


def _validate_model_effects(*, model_id: str, effects: list[str]) -> set[str]:
    """Validate that a model declares unique non-blank reasoning effect slugs.

    Args:
        model_id: Catalog model identifier used in error messages.
        effects: Ordered reasoning effect identifiers supported by the model.
    Return:
        Set of validated reasoning effect slugs.
    """
    if any(not effect.strip() or len(effect) > 64 for effect in effects):
        raise ValueError(f"model '{model_id}' contains a blank or oversized effect token")
    effect_set = set(effects)
    if len(effect_set) != len(effects):
        raise ValueError(f"model '{model_id}' contains duplicate effect entries")
    return effect_set


def _validate_model_effect_references(
    *,
    model_id: str,
    effects: set[str],
    default_effect: str,
    recommended_effects: ModelRecommendedEffectsSchema,
) -> None:
    """Validate that default and per-role recommended effects belong to supported effects.

    Args:
        model_id: Catalog model identifier used in error messages.
        effects: Supported reasoning effect slugs declared by the model.
        default_effect: Default reasoning effect slug for the model.
        recommended_effects: Per-role recommended effect mapping for the model.
    Return:
        None.
    """
    if default_effect not in effects:
        raise ValueError(f"model '{model_id}' defaultEffect '{default_effect}' is not in effects")
    role_pairs: tuple[tuple[str, str], ...] = (
        ("COORDINATOR", recommended_effects.coordinator),
        ("LEADER_CANDIDATE", recommended_effects.leader_candidate),
        ("WORKER", recommended_effects.worker),
        ("VERIFIER", recommended_effects.verifier),
    )
    missing_roles = [f"{role}='{effect}'" for role, effect in role_pairs if effect not in effects]
    if missing_roles:
        joined = ", ".join(missing_roles)
        raise ValueError(
            f"model '{model_id}' recommendedEffects references unsupported effects: {joined}"
        )


def _validate_multi_effect_model_id(
    *,
    model_id: str,
    provider: CliEngineEnum,
    effect_count: int,
) -> None:
    """Reject baked effort suffixes on multi-effect AGY and Claude canonical model IDs.

    Args:
        model_id: Canonical catalog model identifier.
        provider: Resolved CLI execution engine for the model.
        effect_count: Number of reasoning effects supported by the model.
    Return:
        None.
    """
    if (
        provider in _MULTI_EFFECT_BASE_PROVIDERS
        and effect_count > 1
        and model_id.strip().lower().endswith(_BAKED_EFFORT_SUFFIXES)
    ):
        raise ValueError(
            f"multi-effect {provider.value} model '{model_id}' must not bake an effort suffix"
        )


def _validate_unique_model_ids(*, models: list[BenchmarkModelSpecSchema]) -> set[str]:
    """Ensure every catalog model entry has a unique canonical identifier.

    Args:
        models: Ordered benchmark model specifications from the catalog.
    Return:
        Set of unique model identifiers present in the catalog.
    """
    model_ids = {model.id for model in models}
    if len(model_ids) != len(models):
        raise ValueError("Model catalog contains duplicate model IDs")
    return model_ids


def _validate_catalog_model_references(
    *,
    model_ids: set[str],
    default_model_id: str,
    default_assistant_id: str,
    assistant_ids: list[str],
    seat_defaults: DiscussionSeatDefaultsSchema,
) -> None:
    """Verify every catalog default and assistant pool reference resolves to a listed model.

    Args:
        model_ids: Valid model identifiers declared in ``models``.
        default_model_id: Default primary benchmark model identifier.
        default_assistant_id: Default Discussion assistant model identifier.
        assistant_ids: Ordered Discussion assistant pool model identifiers.
        seat_defaults: Default model identifiers for Discussion seats ``a``, ``moderator``, ``b``.
    Return:
        None.
    """
    required_refs: tuple[tuple[str, str], ...] = (
        ("defaultModelId", default_model_id),
        ("defaultDiscussionAssistantModelId", default_assistant_id),
        ("discussionSeatDefaults.a", seat_defaults.a),
        ("discussionSeatDefaults.moderator", seat_defaults.moderator),
        ("discussionSeatDefaults.b", seat_defaults.b),
        *(("discussionAssistantModelIds", assistant_id) for assistant_id in assistant_ids),
    )
    missing = [f"{label}='{target}'" for label, target in required_refs if target not in model_ids]
    if missing:
        joined = ", ".join(missing)
        raise ValueError(f"Model catalog references unknown model IDs: {joined}")


def _validate_assistant_pool(*, default_assistant_id: str, assistant_ids: list[str]) -> None:
    """Verify Discussion assistant pool uniqueness and default membership.

    Args:
        default_assistant_id: Default Discussion assistant model identifier.
        assistant_ids: Ordered Discussion assistant pool model identifiers.
    Return:
        None.
    """
    if len(set(assistant_ids)) != len(assistant_ids):
        raise ValueError("discussionAssistantModelIds must not contain duplicate model IDs")
    if default_assistant_id not in assistant_ids:
        raise ValueError(
            "defaultDiscussionAssistantModelId must be included in discussionAssistantModelIds"
        )


def _validate_effect_titles(
    *,
    models: list[BenchmarkModelSpecSchema],
    effect_titles: dict[str, str],
) -> None:
    """Ensure every effect title is non-blank and covers all effects referenced by models.

    Args:
        models: Ordered benchmark model specifications from the catalog.
        effect_titles: Mapping from reasoning effect slug to display title.
    Return:
        None.
    """
    if any(
        not is_valid_effect_key(effect=key) or not title.strip()
        for key, title in effect_titles.items()
    ):
        raise ValueError(
            "effectTitles keys must match ^[a-z][a-z0-9_]{0,31}$ and values must be non-blank"
        )
    missing_effects = sorted(
        {
            effect
            for model in models
            for effect in model.effects
            if effect not in effect_titles or not effect_titles[effect].strip()
        }
    )
    if missing_effects:
        joined = ", ".join(missing_effects)
        raise ValueError(f"effectTitles missing non-empty entries for effects: {joined}")


def _validate_effect_runner_efforts(
    *,
    effect_titles: dict[str, str],
    effect_runner_efforts: dict[str, str],
) -> None:
    """Ensure effectRunnerEfforts covers exact effectTitles keys with valid native runner efforts.

    Args:
        effect_titles: Mapping from catalog effect slug to display title.
        effect_runner_efforts: Mapping from catalog effect slug to native CLI runner effort.
    Return:
        None.
    """
    if set(effect_runner_efforts.keys()) != set(effect_titles.keys()):
        raise ValueError("effectRunnerEfforts keys must match effectTitles keys exactly")
    invalid = sorted(
        f"{key}='{runner_effort}'"
        for key, runner_effort in effect_runner_efforts.items()
        if runner_effort not in NATIVE_RUNNER_EFFORTS
    )
    if invalid:
        joined = ", ".join(invalid)
        raise ValueError(
            f"effectRunnerEfforts contains unsupported native runner efforts: {joined}"
        )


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

    @model_validator(mode="after")
    def validate_non_blank_effects(self) -> Self:
        """Ensure all four recommended role effect strings are non-blank.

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
        result = self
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
        effect_set = _validate_model_effects(model_id=self.id, effects=self.effects)
        _validate_model_effect_references(
            model_id=self.id,
            effects=effect_set,
            default_effect=self.default_effect,
            recommended_effects=self.recommended_effects,
        )
        _validate_multi_effect_model_id(
            model_id=self.id,
            provider=CliEngineEnum(self.provider),
            effect_count=len(self.effects),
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
    models: Annotated[
        list[BenchmarkModelSpecSchema],
        Field(min_length=1, max_length=128, description="Ordered active benchmark models."),
    ]

    @model_validator(mode="after")
    def validate_catalog_invariants(self) -> Self:
        """Enforce unique model IDs, valid default/assistant references, and effect title coverage.

        Args:
            None.
        Return:
            Validated ModelCatalogResponse instance.
        """
        require_non_blank_str(value=self.catalog_version, label="catalogVersion")
        model_ids = _validate_unique_model_ids(models=self.models)
        _validate_catalog_model_references(
            model_ids=model_ids,
            default_model_id=self.default_model_id,
            default_assistant_id=self.default_discussion_assistant_model_id,
            assistant_ids=self.discussion_assistant_model_ids,
            seat_defaults=self.discussion_seat_defaults,
        )
        _validate_assistant_pool(
            default_assistant_id=self.default_discussion_assistant_model_id,
            assistant_ids=self.discussion_assistant_model_ids,
        )
        _validate_effect_titles(models=self.models, effect_titles=self.effect_titles)
        _validate_effect_runner_efforts(
            effect_titles=self.effect_titles,
            effect_runner_efforts=self.effect_runner_efforts,
        )
        result = self
        return result
