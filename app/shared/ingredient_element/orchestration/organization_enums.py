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


class OrganizationMissionStateEnum(StrEnum):
    """Native Organization Team Mission lifecycle states (uppercase HTTP labels)."""

    OPEN = "OPEN"
    CLOSED = "CLOSED"


class OrganizationMissionCloseReasonEnum(StrEnum):
    """Reason a native Organization Team Mission was closed."""

    ABANDONED_BEFORE_START = "ABANDONED_BEFORE_START"
    TEAM_RETIRED = "TEAM_RETIRED"
    PLAN_DECIDED = "PLAN_DECIDED"
    PLAN_REPLANNED = "PLAN_REPLANNED"


class OrganizationMissionPlanStateEnum(StrEnum):
    """Evaluation plan lifecycle states of one Mission."""

    DRAFT = "DRAFT"
    STARTED = "STARTED"
    DECIDED = "DECIDED"
    REPLANNED = "REPLANNED"


class OrganizationObligationStatusEnum(StrEnum):
    """Current verdict status of one pre-declared obligation."""

    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    CONFIRMED_UNFULFILLED = "CONFIRMED_UNFULFILLED"


class OrganizationVerdictEnum(StrEnum):
    """Independent verdict recorded against one obligation."""

    ACCEPTED = "ACCEPTED"
    CONFIRMED_UNFULFILLED = "CONFIRMED_UNFULFILLED"


class OrganizationCandidateResponseEnum(StrEnum):
    """Leadership candidate response recorded by the operator."""

    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    UNAVAILABLE = "UNAVAILABLE"


class OrganizationCandidateEffectiveResponseEnum(StrEnum):
    """Leadership candidate response as seen by merit evaluation."""

    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    UNAVAILABLE = "UNAVAILABLE"
    NO_RESPONSE = "NO_RESPONSE"


class OrganizationCandidateEvidenceKindEnum(StrEnum):
    """Kind of evidence recorded for one leadership candidate."""

    SUBSTANTIVE_WORK = "SUBSTANTIVE_WORK"
    QUALIFICATION = "QUALIFICATION"


class OrganizationPerformanceStateEnum(StrEnum):
    """Per-member performance evaluability against one plan."""

    NOT_EVALUABLE = "NOT_EVALUABLE"
    PENDING = "PENDING"
    FINAL = "FINAL"


class OrganizationDispositionKindEnum(StrEnum):
    """Kind of disposition recorded for one started plan."""

    PENDING_REVIEW = "PENDING_REVIEW"
    HOLD = "HOLD"
    DECIDED = "DECIDED"
    REPLAN = "REPLAN"


class OrganizationMeritOutcomeEnum(StrEnum):
    """Initial merit selection outcome of one disposition."""

    SELECTED = "SELECTED"
    LEADERLESS = "LEADERLESS"
    HOLD = "HOLD"


class OrganizationMeritHoldReasonEnum(StrEnum):
    """Reason an initial merit selection is held for new facts."""

    REVALIDATION_REQUIRED = "REVALIDATION_REQUIRED"
    MISSING_SUBSTANTIVE_WORK_EVIDENCE = "MISSING_SUBSTANTIVE_WORK_EVIDENCE"
    MISSING_QUALIFICATION_EVIDENCE = "MISSING_QUALIFICATION_EVIDENCE"
    MISSING_PERFORMANCE_EVALUATION = "MISSING_PERFORMANCE_EVALUATION"
    PERFORMANCE_NOT_FINAL = "PERFORMANCE_NOT_FINAL"
    TOP_CANDIDATE_UNAVAILABLE = "TOP_CANDIDATE_UNAVAILABLE"
    TOP_CANDIDATE_NO_RESPONSE = "TOP_CANDIDATE_NO_RESPONSE"


class OrganizationMeritLeaderlessReasonEnum(StrEnum):
    """Reason an initial merit selection left the Team without a leader."""

    NO_ELIGIBLE_CANDIDATE = "NO_ELIGIBLE_CANDIDATE"
    EXACT_TIE = "EXACT_TIE"


class OrganizationMissionLimitEnum(IntEnum):
    """Native Organization Mission request bounds mirrored from the frozen slice-2 contract."""

    MAX_PURPOSE_BYTES = 1_024
    MAX_ACCEPTANCE_CRITERIA_BYTES = 2_048
    MAX_TEXT_CHARS = 1_024
    MIN_OBLIGATION_WEIGHT = 1
    MAX_OBLIGATION_WEIGHT = 1_000_000
    MIN_OBLIGATIONS = 1
    MAX_OBLIGATIONS = 32
    MAX_CANDIDATES = 8


class OrganizationMotionKindEnum(StrEnum):
    """Kind of native Organization Team governance motion."""

    RECALL = "RECALL"
    SUCCESSOR_ELECTION = "SUCCESSOR_ELECTION"


class OrganizationMotionStateEnum(StrEnum):
    """Lifecycle state of one governance motion."""

    OPEN = "OPEN"
    CLOSED = "CLOSED"


class OrganizationMotionOutcomeEnum(StrEnum):
    """Closed outcome of one recall or successor election motion."""

    RECALLED = "RECALLED"
    RETAINED = "RETAINED"
    INVALIDATED = "INVALIDATED"
    ELECTED = "ELECTED"
    NOT_ELECTED = "NOT_ELECTED"
    NO_QUORUM = "NO_QUORUM"
    VOIDED = "VOIDED"


class OrganizationMotionVoidReasonEnum(StrEnum):
    """Reason a governance motion became moot and was voided at close."""

    LEADERSHIP_CHANGED = "LEADERSHIP_CHANGED"
    NOMINEE_LEFT = "NOMINEE_LEFT"
    TEAM_RETIRED = "TEAM_RETIRED"


class OrganizationMotionPositionEnum(StrEnum):
    """Position of one frozen roster member within a governance motion."""

    INCUMBENT = "INCUMBENT"
    NOMINEE = "NOMINEE"
    MEMBER = "MEMBER"


class OrganizationMotionEligibilityEnum(StrEnum):
    """Voter eligibility of one frozen roster member, decided at open."""

    TENURE = "TENURE"
    FINALIZED_PERFORMANCE = "FINALIZED_PERFORMANCE"
    INELIGIBLE = "INELIGIBLE"
    EXCLUDED_INCUMBENT = "EXCLUDED_INCUMBENT"


class OrganizationBallotChoiceEnum(StrEnum):
    """Choice recorded by one immutable governance ballot."""

    YES = "YES"
    NO = "NO"
    ABSTAIN = "ABSTAIN"


class OrganizationGovernanceLimitEnum(IntEnum):
    """Native Organization governance wire bounds mirrored from the frozen slice-3 contract."""

    MIN_REGISTERED_MEMBERS = 1
    MIN_ELECTORATE = 2
    MAX_ELECTORATE = 8
    MIN_REQUIRED_QUORUM = 1
    MIN_YES_VOTES = 2
    OPEN_MOTION_REVISION = 1
    CLOSED_MOTION_REVISION = 2
    MAX_MOTION_SUMMARIES = 32
