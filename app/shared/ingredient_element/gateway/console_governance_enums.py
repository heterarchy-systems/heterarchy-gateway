"""Governance budgets for Console organization governance snapshots."""

from enum import IntEnum


class ConsoleGovernanceBudgetEnum(IntEnum):
    """Count and time budgets for workspace organization governance and SLA elections."""

    ELECTION_SLA_MS = 300_000
    VOTER_TENURE_THRESHOLD_MS = 3_600_000
    VOTER_PERFORMANCE_THRESHOLD_PCT = 30
    DEFAULT_AUTO_FORM_THRESHOLD_N = 3
