"""Closed wire vocabularies and read budgets for Orchestration Organization surfaces."""

from enum import IntEnum, StrEnum


class TeamStateEnum(StrEnum):
    """Durable Team lifecycle states serialized as lowercase HTTP labels."""

    ACTIVE = "active"
    RETIRED = "retired"


class TeamMembershipStateEnum(StrEnum):
    """Durable Team membership states serialized as lowercase HTTP labels."""

    JOINED = "joined"
    LEFT = "left"


class LeadershipStateEnum(StrEnum):
    """Durable Leadership scope states serialized as snake_case HTTP labels."""

    LEADERLESS = "leaderless"
    BOOTSTRAPPING = "bootstrapping"
    STABILIZING = "stabilizing"
    ACTIVE = "active"
    ELECTING = "electing"
    AUTHORITY_PENDING = "authority_pending"
    FAILOVER_REQUIRED = "failover_required"
    VACANT = "vacant"
    RECOVERY_REQUIRED = "recovery_required"


class ElectionStateEnum(StrEnum):
    """Durable leader election states serialized as snake_case HTTP labels."""

    ELECTING = "electing"
    CLOSED_ELECTED = "closed_elected"
    CLOSED_NO_MAJORITY = "closed_no_majority"
    CANCELLED = "cancelled"


class LeadershipReviewPhaseEnum(StrEnum):
    """Leadership review history phases serialized as snake_case HTTP labels."""

    DEFENSE = "defense"
    DISCUSSION = "discussion"
    BALLOT = "ballot"
    AWAITING_DECISION = "awaiting_decision"
    RESOLVED = "resolved"


class WorkCreditSubjectKindEnum(StrEnum):
    """Deterministic WorkCredit subject kinds emitted by Orchestration."""

    WORKSPACE_PARTICIPATION = "workspace_participation"
    LEGACY_PARTICIPANT = "legacy_participant"


class OrganizationStateEnum(StrEnum):
    """Native Organization lifecycle states serialized as uppercase HTTP labels."""

    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


class OrganizationTeamLeadershipStateEnum(StrEnum):
    """Native Organization Team leadership states serialized as uppercase HTTP labels."""

    LEADERLESS = "LEADERLESS"
    ACTIVE = "ACTIVE"


class OrganizationTeamLeadershipBasisEnum(StrEnum):
    """Reason the current native Organization Team leadership state was recorded."""

    CREATED = "CREATED"
    MERIT_SELECTED = "MERIT_SELECTED"
    RECALLED = "RECALLED"
    SUCCESSOR = "SUCCESSOR"
    VACATED = "VACATED"


class OrganizationLimitEnum(IntEnum):
    """Native Organization request bounds mirrored from the frozen slice-1 contract."""

    MIN_TEAM_MEMBERS = 2
    MAX_TEAM_MEMBERS = 8
    MAX_DISPLAY_NAME_CHARS = 128
    MAX_PURPOSE_CHARS = 2_048
    MAX_TEAM_NAME_CHARS = 128
    MAX_TEAM_PURPOSE_CHARS = 2_048
    MAX_ROLE_CHARS = 64


class OrganizationBudgetEnum(IntEnum):
    """Authoritative read page ceilings mirrored from Orchestration Operations."""

    MAX_TEAMS_PER_READ = 256
    MAX_TEAM_MEMBERS_PER_READ = 256
    MAX_LEADERSHIP_HISTORY_LIMIT = 64
