"""Pure structural and cross-reference invariant validators for Console model catalogs."""

from dataclasses import dataclass
from typing import Final

from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.wire_scalar_types import require_non_blank_str
from app.shared.utils.model_policy import NATIVE_RUNNER_EFFORTS, is_valid_effect_key

DEFAULT_SWITCH_COOLDOWN_SECONDS: Final[int] = 120
DEFAULT_MAX_SWITCH_COOLDOWN_SECONDS: Final[int] = 900
MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS: Final[int] = 86_400
DEFAULT_MAX_AUTO_SWITCHES_PER_TURN: Final[int] = 3
MAX_ALLOWED_AUTO_SWITCHES_PER_TURN: Final[int] = 10

_BAKED_EFFORT_SUFFIXES: tuple[str, ...] = ("-low", "-medium", "-high", "-xhigh", "-max", "-extra")
_MULTI_EFFECT_BASE_PROVIDERS: tuple[CliEngineEnum, ...] = (
    CliEngineEnum.AGY,
    CliEngineEnum.CLAUDE,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class LaneValidationInput:
    """Immutable snapshot of one task-lane specification for cross-reference validation."""

    lane_id: str
    default_model_id: str
    default_effect: str
    role_models: tuple[tuple[str, str | None], ...]
    role_effects: tuple[tuple[str, str | None], ...]
    fallback_chain: list[str] | None


def validate_fallback_chain_entries(*, ids: list[str] | None, label: str) -> None:
    """Ensure every optional fallback-chain model reference is non-blank.

    Args:
        ids: Optional fallback model identifier list.
        label: Field label used in validation errors.
    Return:
        None.
    """
    if ids is None:
        return
    for entry in ids:
        require_non_blank_str(value=entry, label=label)


def validate_model_effects(*, model_id: str, effects: list[str]) -> set[str]:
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


def validate_model_effect_references(
    *,
    model_id: str,
    effects: set[str],
    default_effect: str,
    role_pairs: tuple[tuple[str, str | None], ...],
) -> None:
    """Validate that default and per-role recommended effects belong to supported effects.

    Args:
        model_id: Catalog model identifier used in error messages.
        effects: Supported reasoning effect slugs declared by the model.
        default_effect: Default reasoning effect slug for the model.
        role_pairs: Ordered ``(ROLE, optional_effect)`` recommended pairs.
    Return:
        None.
    """
    if default_effect not in effects:
        raise ValueError(f"model '{model_id}' defaultEffect '{default_effect}' is not in effects")
    missing_roles = [
        f"{role}='{effect}'"
        for role, effect in role_pairs
        if effect is not None and effect not in effects
    ]
    if missing_roles:
        joined = ", ".join(missing_roles)
        raise ValueError(
            f"model '{model_id}' recommendedEffects references unsupported effects: {joined}"
        )


def validate_multi_effect_model_id(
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


def validate_unique_model_ids(*, ordered_ids: list[str]) -> set[str]:
    """Ensure every catalog model entry has a unique canonical identifier.

    Args:
        ordered_ids: Ordered list of model identifiers declared in the catalog.
    Return:
        Set of unique model identifiers present in the catalog.
    """
    model_ids = set(ordered_ids)
    if len(model_ids) != len(ordered_ids):
        raise ValueError("Model catalog contains duplicate model IDs")
    return model_ids


def validate_catalog_model_references(
    *,
    model_ids: set[str],
    default_model_id: str,
    default_assistant_id: str,
    assistant_ids: list[str],
    seat_pairs: tuple[tuple[str, str], ...],
) -> None:
    """Verify every catalog default and assistant pool reference resolves to a listed model.

    Args:
        model_ids: Valid model identifiers declared in ``models``.
        default_model_id: Default primary benchmark model identifier.
        default_assistant_id: Default Discussion assistant model identifier.
        assistant_ids: Ordered Discussion assistant pool model identifiers.
        seat_pairs: Ordered ``(label, model_id)`` pairs for Discussion seats.
    Return:
        None.
    """
    required_refs: tuple[tuple[str, str], ...] = (
        ("defaultModelId", default_model_id),
        ("defaultDiscussionAssistantModelId", default_assistant_id),
        *seat_pairs,
        *(("discussionAssistantModelIds", assistant_id) for assistant_id in assistant_ids),
    )
    missing = [f"{label}='{target}'" for label, target in required_refs if target not in model_ids]
    if missing:
        joined = ", ".join(missing)
        raise ValueError(f"Model catalog references unknown model IDs: {joined}")


def validate_assistant_pool(*, default_assistant_id: str, assistant_ids: list[str]) -> None:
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


def validate_effect_titles(
    *,
    models_effects_by_id: dict[str, set[str]],
    effect_titles: dict[str, str],
) -> None:
    """Ensure every effect title is non-blank and covers all effects referenced by models.

    Args:
        models_effects_by_id: Mapping from model identifier to its declared effect slugs.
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
            for effects in models_effects_by_id.values()
            for effect in effects
            if effect not in effect_titles or not effect_titles[effect].strip()
        }
    )
    if missing_effects:
        joined = ", ".join(missing_effects)
        raise ValueError(f"effectTitles missing non-empty entries for effects: {joined}")


def validate_effect_runner_efforts(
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


def _validate_fallback_list(
    *,
    chain_label: str,
    self_id: str,
    self_error_message: str,
    fallback_ids: list[str],
    valid_model_ids: set[str],
) -> None:
    """Validate target existence, no self-reference, and uniqueness for one fallback chain.

    Args:
        chain_label: Diagnostic prefix naming the owning model or lane fallback chain.
        self_id: Disallowed self/default model identifier.
        self_error_message: Error raised if the chain references ``self_id``.
        fallback_ids: Ordered fallback model identifiers.
        valid_model_ids: Complete set of declared catalog model identifiers.
    Return:
        None.
    """
    seen: set[str] = set()
    lower_source = self_id.lower()
    for fallback_id in fallback_ids:
        if fallback_id not in valid_model_ids:
            raise ValueError(f"{chain_label} references unknown model '{fallback_id}'")
        lower_target = fallback_id.lower()
        if lower_target == lower_source:
            raise ValueError(self_error_message)
        if lower_target in seen:
            raise ValueError(f"{chain_label} contains duplicate model '{fallback_id}'")
        seen.add(lower_target)


def _detect_fallback_cycle(
    *,
    node: str,
    adjacency: dict[str, list[str]],
    visit_state: dict[str, int],
    path: list[str],
) -> None:
    """Detect directed cycles in model fallback chains via three-color DFS.

    Args:
        node: Current canonical model identifier being explored.
        adjacency: Directed mapping from model identifier to ordered fallback identifiers.
        visit_state: Per-model traversal state (0=unvisited, 1=visiting, 2=visited).
        path: Active recursion path for diagnostic cycle reporting.
    Return:
        None.
    """
    visit_state[node] = 1
    path.append(node)
    for target in adjacency.get(node, []):
        state = visit_state.get(target, 0)
        if state == 1:
            cycle_start = path.index(target) if target in path else 0
            cycle = " -> ".join([*path[cycle_start:], target])
            raise ValueError(f"Cyclic model fallbackChain detected: {cycle}")
        if state == 0:
            _detect_fallback_cycle(
                node=target,
                adjacency=adjacency,
                visit_state=visit_state,
                path=path,
            )
    path.pop()
    visit_state[node] = 2


def validate_model_fallback_graphs(
    *,
    model_fallbacks: tuple[tuple[str, list[str] | None], ...],
    model_ids: set[str],
) -> None:
    """Validate all model fallback lists and reject directed fallback cycles.

    Args:
        model_fallbacks: Tuple of ``(model_id, optional_fallback_chain)`` pairs from catalog models.
        model_ids: Set of valid catalog model identifiers.
    Return:
        None.
    """
    adjacency: dict[str, list[str]] = {}
    for model_id, chain in model_fallbacks:
        entries = chain if chain is not None else []
        _validate_fallback_list(
            chain_label=f"model '{model_id}' fallbackChain",
            self_id=model_id,
            self_error_message=f"model '{model_id}' cannot reference itself in fallbackChain",
            fallback_ids=entries,
            valid_model_ids=model_ids,
        )
        adjacency[model_id] = entries
    visit_state: dict[str, int] = {}
    path: list[str] = []
    for model_id, _ in model_fallbacks:
        if visit_state.get(model_id, 0) == 0:
            _detect_fallback_cycle(
                node=model_id,
                adjacency=adjacency,
                visit_state=visit_state,
                path=path,
            )


def validate_catalog_failover_policy(
    *,
    default_cooldown: int | None,
    max_cooldown: int | None,
    max_switches: int | None,
) -> None:
    """Validate optional catalog cooldown bounds and per-turn auto-switch limits.

    Args:
        default_cooldown: Optional baseline failover cooldown in seconds.
        max_cooldown: Optional maximum failover backoff cooldown in seconds.
        max_switches: Optional per-turn automatic switch cap.
    Return:
        None.
    """
    if default_cooldown is not None and not (
        1 <= default_cooldown <= MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS
    ):
        raise ValueError(
            f"defaultSwitchCooldownSeconds must be within 1..={MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS}"
        )
    if max_cooldown is not None and not (1 <= max_cooldown <= MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS):
        raise ValueError(
            f"maxSwitchCooldownSeconds must be within 1..={MAX_ALLOWED_SWITCH_COOLDOWN_SECONDS}"
        )
    effective_default = (
        default_cooldown if default_cooldown is not None else DEFAULT_SWITCH_COOLDOWN_SECONDS
    )
    if max_cooldown is not None and max_cooldown < effective_default:
        raise ValueError("maxSwitchCooldownSeconds must be >= defaultSwitchCooldownSeconds")
    if max_switches is not None and not (1 <= max_switches <= MAX_ALLOWED_AUTO_SWITCHES_PER_TURN):
        raise ValueError(
            f"maxAutoSwitchesPerTurn must be within 1..={MAX_ALLOWED_AUTO_SWITCHES_PER_TURN}"
        )


def _validate_lane_role_overrides(
    *,
    lane_key: str,
    spec: LaneValidationInput,
    default_effects: set[str],
    models_effects_by_id: dict[str, set[str]],
) -> None:
    """Verify lane per-role model overrides exist and effect overrides match resolved models.

    Args:
        lane_key: Map key under ``lanes`` owning the lane spec.
        spec: Immutable LaneValidationInput instance.
        default_effects: Declared effect slugs for the lane's default model.
        models_effects_by_id: Mapping from canonical catalog model ID to its declared effects.
    Return:
        None.
    """
    role_models_map = dict(spec.role_models)
    for role_name, override_model in spec.role_models:
        if override_model is not None and override_model not in models_effects_by_id:
            raise ValueError(
                f"lanes.{lane_key}.roleModels.{role_name} references unknown model '{override_model}'"
            )
    for role_name, override_effect in spec.role_effects:
        if override_effect is None:
            continue
        target_model_id = role_models_map.get(role_name)
        allowed_effects = (
            models_effects_by_id[target_model_id]
            if target_model_id is not None
            else default_effects
        )
        if override_effect not in allowed_effects:
            model_label = target_model_id if target_model_id is not None else spec.default_model_id
            raise ValueError(
                f"lanes.{lane_key}.roleEffects.{role_name} references unsupported effect "
                f"'{override_effect}' for model '{model_label}'"
            )


def validate_catalog_lanes(
    *,
    lanes: dict[str, LaneValidationInput] | None,
    models_effects_by_id: dict[str, set[str]],
) -> None:
    """Validate every task-lane routing entry against declared catalog models and effects.

    Args:
        lanes: Optional mapping of task-lane slug to LaneValidationInput.
        models_effects_by_id: Mapping from canonical catalog model ID to its declared effects.
    Return:
        None.
    """
    if lanes is None:
        return
    valid_model_ids = set(models_effects_by_id)
    for lane_key, spec in lanes.items():
        if not is_valid_effect_key(effect=lane_key):
            raise ValueError(f"lanes key '{lane_key}' must match ^[a-z][a-z0-9_]{{0,31}}$")
        if spec.lane_id != lane_key:
            raise ValueError(f"lanes.{lane_key}.laneId must match map key '{lane_key}'")
        default_effects = models_effects_by_id.get(spec.default_model_id)
        if default_effects is None:
            raise ValueError(
                f"lanes.{lane_key}.defaultModelId references unknown model '{spec.default_model_id}'"
            )
        if spec.default_effect not in default_effects:
            raise ValueError(
                f"lanes.{lane_key}.defaultEffect '{spec.default_effect}' is not in "
                f"model '{spec.default_model_id}' effects"
            )
        _validate_lane_role_overrides(
            lane_key=lane_key,
            spec=spec,
            default_effects=default_effects,
            models_effects_by_id=models_effects_by_id,
        )
        if spec.fallback_chain is not None:
            _validate_fallback_list(
                chain_label=f"lanes.{lane_key}.fallbackChain",
                self_id=spec.default_model_id,
                self_error_message=(
                    f"lanes.{lane_key}.fallbackChain cannot include its own defaultModelId "
                    f"'{spec.default_model_id}'"
                ),
                fallback_ids=spec.fallback_chain,
                valid_model_ids=valid_model_ids,
            )
