"""Governance enums and budgets for console organization teams, leader elections and proposals."""

from enum import IntEnum, StrEnum


class TeamMemberRoleEnum(StrEnum):
    """Organization role of one team member."""

    ORCHESTRATOR = "ORCHESTRATOR"
    LEADER = "LEADER"
    WORKER = "WORKER"
    VERIFIER = "VERIFIER"


class TeamStatusEnum(StrEnum):
    """Lifecycle status of a team."""

    ACTIVE = "ACTIVE"
    ELECTING_LEADER = "ELECTING_LEADER"
    STANDBY = "STANDBY"


class ElectionStateEnum(StrEnum):
    """Leader election state."""

    OPEN = "OPEN"
    ELECTED = "ELECTED"
    EXPIRED_FALLBACK = "EXPIRED_FALLBACK"


class BallotChoiceEnum(StrEnum):
    """Election ballot choice."""

    YES = "YES"
    NO = "NO"
    ABSTAIN = "ABSTAIN"


class ProposalVerdictEnum(StrEnum):
    """Governance proposal verdict."""

    PASS = "PASS"  # noqa: S105 - verdict label, not a credential
    WARN = "WARN"
    BLOCK = "BLOCK"


class ProposalStateEnum(StrEnum):
    """Governance proposal state."""

    OPEN = "OPEN"
    PASSED = "PASSED"
    BLOCKED = "BLOCKED"


class ConsoleModelEffectEnum(StrEnum):
    """Reasoning-effect suffixes appended to Page-selected governance models."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    ULTRA = "ultra"
    MAX = "max"
    EXTRA = "extra"
    MINIMAL = "minimal"
    FLASH = "flash"


class ConsoleGovernanceBudgetEnum(IntEnum):
    """Count and time budgets for workspace organization governance and SLA elections."""

    ELECTION_SLA_MS = 300_000
    VOTER_TENURE_THRESHOLD_MS = 3_600_000
    VOTER_PERFORMANCE_THRESHOLD_PCT = 30
    DEFAULT_AUTO_FORM_THRESHOLD_N = 3
    DEFAULT_PROPOSAL_QUORUM = 3
    MAX_TEAMS_PER_WORKSPACE = 4
    MAX_TEAM_MEMBERS = 12
