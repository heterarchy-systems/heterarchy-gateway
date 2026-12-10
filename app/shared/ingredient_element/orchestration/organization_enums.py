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
    """Native Organization Mission request bounds mirrored from the slice-2 and slice-4 contracts.

    A published obligation weight is its difficulty in stars (slice 4). Reads carry no upper
    weight bound, so plans published before slice 4 stay readable.
    """

    MAX_PURPOSE_BYTES = 1_024
    MAX_ACCEPTANCE_CRITERIA_BYTES = 2_048
    MAX_TEXT_CHARS = 1_024
    MIN_OBLIGATION_WEIGHT = 1
    MAX_OBLIGATION_STARS = 5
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
    NOT_RUN = "NOT_RUN"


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
    """Choice of one counted ballot row shown by a motion read."""

    YES = "YES"
    NO = "NO"
    ABSTAIN = "ABSTAIN"


class OrganizationGovernanceLimitEnum(IntEnum):
    """Native Organization governance wire bounds mirrored from the slice-3 to slice-5 contracts."""

    MIN_REGISTERED_MEMBERS = 1
    MIN_ELECTORATE = 2
    MAX_ELECTORATE = 8
    MIN_REQUIRED_QUORUM = 1
    MIN_YES_VOTES = 2
    OPEN_MOTION_REVISION = 1
    CLOSED_MOTION_REVISION = 2
    MAX_MOTION_SUMMARIES = 32
    MIN_SELECTION_ROUND = 1
    MAX_OWNER_GROUNDS_CHARS = 1_000


class OrganizationSuccessorStandingEnum(StrEnum):
    """Where a Team stands on the way to a successor, projected by the governance read."""

    NOT_APPLICABLE = "NOT_APPLICABLE"
    NO_QUALIFIED_MEMBER = "NO_QUALIFIED_MEMBER"
    SELECTION_DUE = "SELECTION_DUE"
    SELECTION_OPEN = "SELECTION_OPEN"
    WAITING_REOPEN = "WAITING_REOPEN"
    OWNER_DECISION_DUE = "OWNER_DECISION_DUE"
    OWNER_DECISION_OPEN = "OWNER_DECISION_OPEN"
    TEAM_TOO_SMALL = "TEAM_TOO_SMALL"


class OrganizationSuccessorWaitingReasonEnum(StrEnum):
    """Why a WAITING_REOPEN Team waits before a new successor selection opens."""

    REOPEN_TIMER = "REOPEN_TIMER"
    ORCHESTRATOR_KEPT = "ORCHESTRATOR_KEPT"


class OrganizationSuccessorSelectionStateEnum(StrEnum):
    """Lifecycle state of one system-run successor selection."""

    OPEN = "OPEN"
    CLOSED = "CLOSED"


class OrganizationSuccessorSelectionPhaseEnum(StrEnum):
    """Current phase of one successor selection."""

    STATEMENTS = "STATEMENTS"
    VERIFICATION = "VERIFICATION"


class OrganizationSuccessorSelectionOutcomeEnum(StrEnum):
    """Decided outcome of one successor selection."""

    SELECTED = "SELECTED"
    NOT_SELECTED = "NOT_SELECTED"
    VOIDED = "VOIDED"


class OrganizationSuccessorNotSelectedReasonEnum(StrEnum):
    """Reason a successor selection closed NOT_SELECTED."""

    NO_ACCEPTED_CANDIDATE = "NO_ACCEPTED_CANDIDATE"
    EXACT_TIE = "EXACT_TIE"


class OrganizationSuccessorSelectionVoidReasonEnum(StrEnum):
    """Reason a successor selection became moot and was voided."""

    LEADERSHIP_CHANGED = "LEADERSHIP_CHANGED"
    TEAM_RETIRED = "TEAM_RETIRED"
    TEAM_TOO_SMALL = "TEAM_TOO_SMALL"


class OrganizationSuccessorDisqualifiedReasonEnum(StrEnum):
    """Reason a member of the frozen selection snapshot did not qualify as a candidate."""

    EXCLUDED_INCUMBENT = "EXCLUDED_INCUMBENT"
    NOT_EVALUABLE = "NOT_EVALUABLE"
    BELOW_MINIMUM_WORK = "BELOW_MINIMUM_WORK"
    NO_HIGH_DIFFICULTY_WORK = "NO_HIGH_DIFFICULTY_WORK"
    BELOW_MINIMUM_RATE = "BELOW_MINIMUM_RATE"


class OrganizationSuccessorMemberStandingEnum(StrEnum):
    """Final standing of one selection member, set when the selection is decided."""

    NOT_JOINED = "NOT_JOINED"
    NOT_QUALIFIED = "NOT_QUALIFIED"
    DECLINED = "DECLINED"
    INVALID = "INVALID"
    NO_STATEMENT = "NO_STATEMENT"
    NOT_ACCEPTED = "NOT_ACCEPTED"
    ACCEPTED = "ACCEPTED"


class OrganizationSuccessorStatementStateEnum(StrEnum):
    """Mechanical check result of one candidate statement."""

    DECLINED = "DECLINED"
    INVALID = "INVALID"
    VALID = "VALID"


class OrganizationSuccessorStatementInvalidReasonEnum(StrEnum):
    """Reason one candidate statement was recorded INVALID."""

    MISSING_SECTION = "MISSING_SECTION"
    SECTION_OUT_OF_BOUNDS = "SECTION_OUT_OF_BOUNDS"
    BAD_CITATION = "BAD_CITATION"
    DECLINE_REASON_MISSING = "DECLINE_REASON_MISSING"
    MALFORMED_REPLY = "MALFORMED_REPLY"


class OrganizationSuccessorCriterionEnum(StrEnum):
    """Understanding criterion the verifier judges on a VALID statement."""

    GOAL = "GOAL"
    PLAN = "PLAN"
    RISKS = "RISKS"
    HANDOVER = "HANDOVER"


class OrganizationSuccessorJudgmentEnum(StrEnum):
    """Verifier judgment of one statement criterion."""

    MET = "MET"
    UNMET = "UNMET"
    UNOBSERVED = "UNOBSERVED"


class OrganizationGovernanceTurnSubjectKindEnum(StrEnum):
    """Act a backend-driven governance turn asks its agent for, at Team or Organization level."""

    SUCCESSOR_STATEMENT = "SUCCESSOR_STATEMENT"
    SUCCESSOR_VERDICT = "SUCCESSOR_VERDICT"
    RECALL_OPINION = "RECALL_OPINION"
    RECALL_BALLOT = "RECALL_BALLOT"
    ORCHESTRATOR_OPINION = "ORCHESTRATOR_OPINION"
    ORCHESTRATOR_BALLOT = "ORCHESTRATOR_BALLOT"
    ORCHESTRATOR_STATEMENT = "ORCHESTRATOR_STATEMENT"
    ORCHESTRATOR_VERDICT = "ORCHESTRATOR_VERDICT"


class OrganizationGovernanceTurnStateEnum(StrEnum):
    """Lifecycle state of one backend-driven governance turn."""

    PENDING = "PENDING"
    DISPATCHED = "DISPATCHED"
    COMPLETED = "COMPLETED"
    MALFORMED = "MALFORMED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    LOST = "LOST"
    CANCELLED = "CANCELLED"


class OrganizationOwnerDecisionKindEnum(StrEnum):
    """Condition that asks the Organization owner for a decision."""

    SUCCESSOR_SELECTION_STALLED = "SUCCESSOR_SELECTION_STALLED"
    VERIFIER_UNAVAILABLE = "VERIFIER_UNAVAILABLE"
    RECALL_REVIEW = "RECALL_REVIEW"


class OrganizationOwnerDecisionStateEnum(StrEnum):
    """Lifecycle state of one owner decision."""

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
    SUPERSEDED = "SUPERSEDED"


class OrganizationOwnerResolutionEnum(StrEnum):
    """Owner answer to an OPEN decision; which answers fit a decision kind is backend policy."""

    RETRY = "RETRY"
    KEEP_ORCHESTRATOR = "KEEP_ORCHESTRATOR"
    REINSTATE_VERIFIER = "REINSTATE_VERIFIER"
    KEEP = "KEEP"
    REPLACE = "REPLACE"


class OrganizationRecallOriginEnum(StrEnum):
    """What opened an agent-driven recall."""

    SIGNAL = "SIGNAL"
    OWNER_REQUEST = "OWNER_REQUEST"


class OrganizationRecallPhaseEnum(StrEnum):
    """Current phase of an agent-driven recall."""

    OPINIONS = "OPINIONS"
    BALLOTS = "BALLOTS"


class OrganizationRecallVoidCauseEnum(StrEnum):
    """Real cause of a VOIDED agent-driven recall that the motion void reason cannot hold."""

    NOT_RUN = "NOT_RUN"


class OrganizationRecallActKindEnum(StrEnum):
    """Kind of one recorded recall ballot act."""

    YES = "YES"
    NO = "NO"
    ABSTAIN = "ABSTAIN"
    INVALID = "INVALID"


class OrganizationRecallInvalidCodeEnum(StrEnum):
    """Why a recall ballot act was recorded INVALID."""

    MALFORMED_REPLY = "MALFORMED_REPLY"
    NO_REPLY = "NO_REPLY"
    ACTOR_SKIPPED = "ACTOR_SKIPPED"


class OrganizationRecallExclusionReasonEnum(StrEnum):
    """Why a member was left out of a recall electorate."""

    UNRESPONSIVE = "UNRESPONSIVE"


class OrganizationRecallSignalKindEnum(StrEnum):
    """Fact pattern that raised a recall signal."""

    POOR_MISSION_RESULT = "POOR_MISSION_RESULT"


class OrganizationRecallSignalStateEnum(StrEnum):
    """Lifecycle state of one recall signal."""

    PENDING = "PENDING"
    OPENED = "OPENED"
    ESCALATED = "ESCALATED"
    COVERED = "COVERED"
    DISMISSED = "DISMISSED"


class OrganizationRecallSignalCloseReasonEnum(StrEnum):
    """Why a recall signal closed."""

    RECALLED = "RECALLED"
    RETAINED = "RETAINED"
    KEPT = "KEPT"
    REPLACED = "REPLACED"
    COVERED_BY_OPEN_RECALL = "COVERED_BY_OPEN_RECALL"
    COVERED_BY_RETENTION = "COVERED_BY_RETENTION"
    LEADERSHIP_CHANGED = "LEADERSHIP_CHANGED"
    TEAM_RETIRED = "TEAM_RETIRED"
    ORGANIZATION_ARCHIVED = "ORGANIZATION_ARCHIVED"


class OrganizationRecallReviewCauseEnum(StrEnum):
    """Why a recall signal was escalated to the owner as a RECALL_REVIEW decision."""

    RETAINED_BEFORE = "RETAINED_BEFORE"
    TEAM_TOO_SMALL = "TEAM_TOO_SMALL"


class OrganizationGovernanceOpenedKindEnum(StrEnum):
    """Kind of governance subject one advance opened."""

    RECALL = "RECALL"
    SUCCESSOR_SELECTION = "SUCCESSOR_SELECTION"
    OWNER_DECISION = "OWNER_DECISION"


class OrganizationGovernanceDecidedKindEnum(StrEnum):
    """Kind of governance subject one advance decided."""

    RECALL = "RECALL"
    SUCCESSOR_SELECTION = "SUCCESSOR_SELECTION"


class OrganizationGovernanceDecidedOutcomeEnum(StrEnum):
    """Outcome one advance decided: RECALLED/RETAINED/INVALIDATED/VOIDED or SELECTED/NOT_SELECTED/VOIDED.

    INVALIDATED is only a legacy operator motion closed at its deadline.
    """

    RECALLED = "RECALLED"
    RETAINED = "RETAINED"
    INVALIDATED = "INVALIDATED"
    SELECTED = "SELECTED"
    NOT_SELECTED = "NOT_SELECTED"
    VOIDED = "VOIDED"
