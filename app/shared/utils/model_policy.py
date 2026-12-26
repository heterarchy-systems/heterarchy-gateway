"""Shared active, retired, and effect-key policy checks for Gateway boundaries."""

import re

from app.shared.ingredient_element.orchestration.profile_enums import (
    CliEngineEnum,
    RunnerEffortEnum,
)

_EFFECT_KEY_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,31}")
_PROVIDER_PREFIX_TOKENS: tuple[str, ...] = tuple(engine.value for engine in CliEngineEnum)
NATIVE_RUNNER_EFFORTS: tuple[str, ...] = tuple(effort.value for effort in RunnerEffortEnum)
_RETIRED_EXACT_IDENTITIES: tuple[str, ...] = (
    "gpt-5",
    "gpt-6-sol",
    "gemini-3.8-flash",
    "gemini-3-8-flash",
    "gemini-4-argon",
)
_RETIRED_PREFIXES: tuple[str, ...] = (
    "gpt-5.",
    "gpt-5-",
    "gpt-6-sol-",
    "gemini-3.8-flash-",
    "gemini-3-8-flash-",
    "gemini-4-argon-",
)


def is_valid_effect_key(*, effect: str) -> bool:
    """Return True when an effect token matches the catalog effect grammar ``^[a-z][a-z0-9_]{0,31}$``.

    Args:
        effect: Candidate reasoning effect key.
    Return:
        True when ``effect`` is a valid lowercase catalog effect key.
    """
    result = _EFFECT_KEY_PATTERN.fullmatch(effect) is not None
    return result


def normalize_model_identity(*, model: str) -> str:
    """Normalize a model token to lowercase without leading slash or trailing ``:effect``.

    Strips a trailing ``:suffix`` only when the left side is non-empty and not a CLI provider
    prefix (``codex``, ``agy``, ``claude``), and ``suffix`` matches ``^[a-z][a-z0-9_]{0,31}$``.

    Args:
        model: Raw model identifier supplied by a caller or exclusion rule.
    Return:
        Lowercase model identifier with any leading ``/`` and valid ``:effect`` stripped.
    """
    normalized = model.strip().lower().lstrip("/")
    left, separator, suffix = normalized.rpartition(":")
    if (
        separator
        and left
        and left not in _PROVIDER_PREFIX_TOKENS
        and is_valid_effect_key(effect=suffix)
    ):
        normalized = left
    return normalized


def is_retired_model(*, model: str) -> bool:
    """Return True when a model belongs to a retired family (GPT-5.x, GPT-6 Sol, Gemini 3.8 Flash, Gemini 4 Argon).

    Args:
        model: Candidate model identifier (with or without provider prefix, ``:effect``, or
            ``-effort`` suffix).
    Return:
        True if the model is retired; False for active models including ``gpt-6.1-sol``,
        ``gpt-6.2-sol``, ``gemini-helium``, ``agy/claude-*``, and native ``claude-*`` models.
    """
    identity = normalize_model_identity(model=model)
    unprefixed = identity.removeprefix("agy/").removeprefix("claude/")
    result = unprefixed in _RETIRED_EXACT_IDENTITIES or unprefixed.startswith(_RETIRED_PREFIXES)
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
            f"{label} '{model}' is retired "
            "(GPT-5.x, GPT-6 Sol, Gemini 3.8 Flash, and Gemini 4 Argon are retired)"
        )
    result = model
    return result
