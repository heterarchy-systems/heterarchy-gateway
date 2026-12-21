"""Closed wire vocabularies and request bounds for 2-tier Organization Collaborations."""

from enum import IntEnum, StrEnum


class OrganizationCollabStateEnum(StrEnum):
    """Durable lifecycle states of a 2-tier Organization collaboration session."""

    PLANNING = "PLANNING"
    ACTIVE = "ACTIVE"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    SETTLED = "SETTLED"
    FAILED = "FAILED"
    ABORTED = "ABORTED"


class OrganizationCollabSelectionModeEnum(StrEnum):
    """Team selection modes for a 2-tier Organization collaboration session."""

    CEO_AUTONOMOUS = "CEO_AUTONOMOUS"
    EXPLICIT_TEAMS = "EXPLICIT_TEAMS"


class OrganizationCollabTeamRunStateEnum(StrEnum):
    """Durable or terminal run states projected for child team runs in a collaboration."""

    PLANNING = "PLANNING"
    ACTIVE = "ACTIVE"
    CONVERGING = "CONVERGING"
    CANDIDATE_READY = "CANDIDATE_READY"
    REPLAN_REQUESTED = "REPLAN_REQUESTED"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    SETTLED = "SETTLED"
    FAILED = "FAILED"
    ABORTED = "ABORTED"


class OrganizationCollabPacketKindEnum(StrEnum):
    """Official external packet kinds emitted in a 2-tier Organization collaboration."""

    CEO_DISPATCH = "CEO_DISPATCH"
    EXECUTIVE_REPORT = "EXECUTIVE_REPORT"
    PEER_HANDOFF = "PEER_HANDOFF"
    PEER_REJECTION = "PEER_REJECTION"
    CEO_ARBITRATION = "CEO_ARBITRATION"


class OrganizationCollabUnitKindEnum(StrEnum):
    """External collaboration participant unit kinds."""

    ORCHESTRATOR = "ORCHESTRATOR"
    TEAM = "TEAM"


class OrganizationCollabDelegationTriggerEnum(StrEnum):
    """Recorded trigger reasons for CEO full-delegation arbitration or sign-off receipts."""

    PEER_REJECTION_BUDGET_EXHAUSTED = "PEER_REJECTION_BUDGET_EXHAUSTED"
    CROSS_TEAM_VETO_DEADLOCK = "CROSS_TEAM_VETO_DEADLOCK"
    FINAL_COLLAB_SIGN_OFF = "FINAL_COLLAB_SIGN_OFF"


class OrganizationCollabLimitEnum(IntEnum):
    """Bounded request and list query constraints mirrored from Orchestration."""

    MIN_PEER_REJECTION_ROUNDS = 0
    MAX_PEER_REJECTION_ROUNDS = 4
    MAX_LIST_LIMIT = 128
    MAX_CANDIDATE_INTENTS = 16
    MAX_CANDIDATE_ALLOWED_PATHS = 64
    MAX_CANDIDATE_ALLOWED_PATH_BYTES = 65_536
    MAX_CANDIDATE_LAUNCH_REQUEST_BYTES = 131_072
