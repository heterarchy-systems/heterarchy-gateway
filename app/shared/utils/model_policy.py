"""Shared active, retired, and Discussion assistant model policy checks for Gateway boundaries."""

from app.shared.ingredient_element.gateway.console_governance_enums import (
    ConsoleModelEffectEnum,
)

_MODEL_EFFECT_SUFFIXES: tuple[str, ...] = tuple(effect.value for effect in ConsoleModelEffectEnum)
_ASSISTANT_EFFORT_SUFFIXES: tuple[str, ...] = (
    "-low",
    "-medium",
    "-high",
    "-xhigh",
    "-extra",
)
DISCUSSION_ASSISTANT_ALLOWED_MODELS: dict[str, str] = {
    "gpt-6.1-terra": "codex",
    "gpt-6-luna": "codex",
    "gemini-4-hydrogen": "agy",
    "gemini-4-neon": "agy",
}
_RETIRED_EXACT_IDENTITIES: tuple[str, ...] = (
    "gpt-5",
    "gpt-6-sol",
    "gemini-3.8-flash",
    "gemini-3-8-flash",
)
_RETIRED_PREFIXES: tuple[str, ...] = (
    "gpt-5.",
    "gpt-5-",
    "gpt-6-sol-",
    "gemini-3.8-flash-",
    "gemini-3-8-flash-",
)


def normalize_model_identity(*, model: str) -> str:
    """Normalize a model token to lowercase without leading slash or Page effect suffix.

    Args:
        model: Raw model identifier supplied by a caller or exclusion rule.
    Return:
        Lowercase model identifier with any leading ``/`` and recognized ``:effect`` stripped.
    """
    normalized = model.strip().lower().lstrip("/")
    model_id, separator, effect = normalized.rpartition(":")
    if separator and effect in _MODEL_EFFECT_SUFFIXES:
        normalized = model_id
    return normalized


def normalize_discussion_assistant_model_base(*, model: str) -> str:
    """Normalize a Discussion assistant model token to its canonical base family identifier.

    Args:
        model: Candidate assistant model identifier with optional ``/``, ``:effect``, or effort suffix.
    Return:
        Canonical lowercase base model family without effort suffixes.
    """
    base = normalize_model_identity(model=model)
    for suffix in _ASSISTANT_EFFORT_SUFFIXES:
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    result = base
    return result


def is_allowed_discussion_assistant_model(*, provider: str, model: str) -> bool:
    """Return True only when a model and provider belong to the 4-model Discussion assistant pool.

    Args:
        provider: Target CLI provider token (``codex`` or ``agy``).
        model: Candidate assistant model identifier.
    Return:
        True for ``gpt-6.1-terra`` / ``gpt-6-luna`` on ``codex`` and ``gemini-4-hydrogen`` /
        ``gemini-4-neon`` on ``agy``; False for all other active or retired models.
    """
    normalized_provider = provider.strip().lower()
    base = normalize_discussion_assistant_model_base(model=model)
    expected_provider = DISCUSSION_ASSISTANT_ALLOWED_MODELS.get(base)
    result = (
        not is_retired_model(model=model)
        and expected_provider is not None
        and expected_provider == normalized_provider
    )
    return result


def is_retired_model(*, model: str) -> bool:
    """Return True when a model belongs to a retired family (GPT-5.x, GPT-6 Sol, Gemini 3.8 Flash).

    Args:
        model: Candidate model identifier (with or without ``:effect`` or ``-effort`` suffix).
    Return:
        True if the model is retired; False for active models including ``gpt-6.1-sol`` and
        ``gpt-6.2-sol``.
    """
    identity = normalize_model_identity(model=model)
    result = identity in _RETIRED_EXACT_IDENTITIES or identity.startswith(_RETIRED_PREFIXES)
    return result


def require_active_model(*, model: str, label: str = "model") -> str:
    """Reject retired model tokens on write boundaries while preserving original spelling.

    Args:
        model: Non-empty model identifier supplied on a write request.
        label: Field label included in validation errors.
    Return:
        Original active model identifier.
    Raises:
        ValueError: Model belongs to a retired family.
    """
    if is_retired_model(model=model):
        raise ValueError(
            f"{label} '{model}' is retired (GPT-5.x, GPT-6 Sol, and Gemini 3.8 Flash are retired)"
        )
    result = model
    return result
