"""Closed vocabularies and budgets for G5 DAG settlement memory admissions."""

from enum import IntEnum, StrEnum


class MemoryAdmissionDispositionEnum(StrEnum):
    """Closed three-tier admission verdicts emitted at DAG settlement."""

    ADMITTED_AUTO = "ADMITTED_AUTO"
    DEFERRED_TO_DECISION_INBOX = "DEFERRED_TO_DECISION_INBOX"
    REJECTED_EPHEMERAL = "REJECTED_EPHEMERAL"


class MemoryDeferredResolutionStatusEnum(StrEnum):
    """Lifecycle states of a memory candidate staged in the Console Decision Inbox."""

    PENDING = "PENDING"
    PROMOTED = "PROMOTED"
    DEFERRED_HOLD = "DEFERRED_HOLD"
    DISCARDED = "DISCARDED"


class MemoryDeferredDecisionActionEnum(StrEnum):
    """Operator review actions permitted for deferred settlement memory candidates."""

    PROMOTE_TO_ALEXANDRIA = "promote_to_alexandria"
    HOLD = "hold"
    DISCARD = "discard"


class AlexandriaNoteTypeEnum(StrEnum):
    """Note types Alexandria accepts for managed Markdown notes."""

    CONTEXT = "context"
    MEMORY_COMPACT = "memory_compact"
    SKILL = "skill"
    PROMPT = "prompt"
    JOB_PLAN = "job_plan"
    IMPLEMENTATION_HISTORY = "implementation_history"


class ConsoleMemoryBudgetEnum(IntEnum):
    """Bounded payload and timeout limits for G5 settlement memory admission APIs."""

    MAX_CANDIDATES_PER_SETTLEMENT = 32
    MAX_PENDING_DECISIONS = 200
    MAX_TITLE_CHARS = 300
    MAX_PATH_CHARS = 512
    MAX_BODY_CHARS = 131_072
    MAX_RATIONALE_CHARS = 1_000
    MAX_TAGS = 32
    ALEXANDRIA_EXCHANGE_TIMEOUT_SECONDS = 30
    ALEXANDRIA_MAX_RESPONSE_BYTES = 2_097_152
