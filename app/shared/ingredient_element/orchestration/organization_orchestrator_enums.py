"""Closed wire vocabularies of Organization-level governance: replacing the Orchestrator."""

from enum import StrEnum


class OrganizationOrchestratorSignalKindEnum(StrEnum):
    """Fact that raised a signal to vote on replacing the Orchestrator."""

    POOR_DIRECT_RESULT = "POOR_DIRECT_RESULT"
    VERIFIER_STANDING_LOST = "VERIFIER_STANDING_LOST"


class OrganizationOrchestratorSignalCloseReasonEnum(StrEnum):
    """Why an Orchestrator signal stopped being pending."""

    REPLACED = "REPLACED"
    RETAINED = "RETAINED"
    KEPT = "KEPT"
    COVERED_BY_OPEN_VOTE = "COVERED_BY_OPEN_VOTE"
    COVERED_BY_RETENTION = "COVERED_BY_RETENTION"
    COVERED_BY_REPLACEMENT = "COVERED_BY_REPLACEMENT"
    SEAT_CHANGED = "SEAT_CHANGED"
    ORGANIZATION_ARCHIVED = "ORGANIZATION_ARCHIVED"


class OrganizationOrchestratorMistakeFactEnum(StrEnum):
    """What happened to a leader the Orchestrator approved as verifier."""

    RECALLED = "RECALLED"
    REPLACED = "REPLACED"


class OrganizationOrchestratorLeaderStandingEnum(StrEnum):
    """Whether a Team Leader counts in an Organization vote."""

    COUNTED = "COUNTED"
    UNRESPONSIVE = "UNRESPONSIVE"


class OrganizationOrchestratorSeatStandingEnum(StrEnum):
    """Whether the seated Orchestrator is being replaced."""

    SEATED = "SEATED"
    REPLACEMENT_PENDING = "REPLACEMENT_PENDING"


class OrganizationOrchestratorRetentionSourceEnum(StrEnum):
    """What retained the current Orchestrator."""

    SIGNAL_VOTE = "SIGNAL_VOTE"
    OWNER_KEEP = "OWNER_KEEP"
    OWNER_KEEP_CURRENT = "OWNER_KEEP_CURRENT"


class OrganizationOrchestratorCandidateBlockEnum(StrEnum):
    """Why a Team Leader cannot stand for Orchestrator right now."""

    OPEN_RECALL = "OPEN_RECALL"
    OPEN_RECALL_REVIEW = "OPEN_RECALL_REVIEW"
    UNRESPONSIVE = "UNRESPONSIVE"


class OrganizationOrchestratorDisqualifiedReasonEnum(StrEnum):
    """Why a Team Leader does not qualify by merit (the slice 4 list without EXCLUDED_INCUMBENT)."""

    NOT_EVALUABLE = "NOT_EVALUABLE"
    BELOW_MINIMUM_WORK = "BELOW_MINIMUM_WORK"
    NO_HIGH_DIFFICULTY_WORK = "NO_HIGH_DIFFICULTY_WORK"
    BELOW_MINIMUM_RATE = "BELOW_MINIMUM_RATE"


class OrganizationOrchestratorReplacementStateEnum(StrEnum):
    """State of the replacement row of one Orchestrator seat."""

    PENDING = "PENDING"
    SEATED = "SEATED"
    KEPT = "KEPT"


class OrganizationOrchestratorReplacementCauseEnum(StrEnum):
    """What started a replacement."""

    MOTION = "MOTION"
    OWNER_DECISION = "OWNER_DECISION"


class OrganizationOrchestratorReplacementCloserEnum(StrEnum):
    """What closed a replacement."""

    SELECTION = "SELECTION"
    OWNER_DECISION = "OWNER_DECISION"


class OrganizationOrchestratorMotionOutcomeEnum(StrEnum):
    """Outcome of a vote on replacing the Orchestrator."""

    REPLACE = "REPLACE"
    RETAINED = "RETAINED"
    VOIDED = "VOIDED"


class OrganizationOrchestratorVoidReasonEnum(StrEnum):
    """Why an Organization vote or selection was voided."""

    NOT_RUN = "NOT_RUN"
    ORGANIZATION_ARCHIVED = "ORGANIZATION_ARCHIVED"


class OrganizationOrchestratorNotSelectedReasonEnum(StrEnum):
    """Why an Orchestrator selection round selected nobody."""

    NO_STANDING_CANDIDATE = "NO_STANDING_CANDIDATE"
    NO_ACCEPTED_CANDIDATE = "NO_ACCEPTED_CANDIDATE"
    EXACT_TIE = "EXACT_TIE"
    CANDIDATES_DROPPED = "CANDIDATES_DROPPED"
    REFERRED_TO_OWNER = "REFERRED_TO_OWNER"


class OrganizationOrchestratorMemberEligibilityEnum(StrEnum):
    """Whether a selection member may stand or verify in this round."""

    ELIGIBLE = "ELIGIBLE"
    OPEN_RECALL = "OPEN_RECALL"
    OPEN_RECALL_REVIEW = "OPEN_RECALL_REVIEW"
    UNRESPONSIVE = "UNRESPONSIVE"


class OrganizationOrchestratorFixedRoleEnum(StrEnum):
    """Role a member keeps from an earlier round of the same replacement."""

    DECLINED_EARLIER = "DECLINED_EARLIER"
    VERIFIED_EARLIER = "VERIFIED_EARLIER"


class OrganizationOrchestratorCandidacyEnum(StrEnum):
    """What a member's statement turn produced."""

    STOOD = "STOOD"
    DECLINED = "DECLINED"
    INVALID = "INVALID"
    NOT_RUN = "NOT_RUN"
    PENDING = "PENDING"


class OrganizationOrchestratorVerifierPoolEnum(StrEnum):
    """Why a member is in the verifier pool."""

    NOT_QUALIFIED = "NOT_QUALIFIED"
    DECLINED = "DECLINED"
    EARLIER_ROUND = "EARLIER_ROUND"


class OrganizationOrchestratorMemberResultEnum(StrEnum):
    """Result of a STOOD member, set when the selection is decided."""

    ACCEPTED = "ACCEPTED"
    NOT_ACCEPTED = "NOT_ACCEPTED"
    DROPPED = "DROPPED"


class OrganizationOrchestratorDecisionKindEnum(StrEnum):
    """Kind of Organization-level owner decision."""

    ORCHESTRATOR_REVIEW = "ORCHESTRATOR_REVIEW"
    ORCHESTRATOR_APPOINTMENT = "ORCHESTRATOR_APPOINTMENT"
    ORCHESTRATOR_SELECTION_STALLED = "ORCHESTRATOR_SELECTION_STALLED"


class OrganizationOrchestratorDecisionCauseEnum(StrEnum):
    """Why an Organization-level owner decision was opened."""

    RETAINED_BEFORE = "RETAINED_BEFORE"
    TOO_FEW_LEADERS = "TOO_FEW_LEADERS"
    NO_DISINTERESTED_VERIFIER = "NO_DISINTERESTED_VERIFIER"
    FAILED_ROUNDS = "FAILED_ROUNDS"
    NO_CANDIDATE = "NO_CANDIDATE"


class OrganizationOrchestratorResolutionEnum(StrEnum):
    """Owner answer to an Organization-level decision."""

    KEEP = "KEEP"
    REPLACE = "REPLACE"
    APPOINT = "APPOINT"
    KEEP_CURRENT = "KEEP_CURRENT"
    RETRY = "RETRY"


class OrganizationOrchestratorSeatBasisEnum(StrEnum):
    """How an Orchestrator seat began."""

    CREATED = "CREATED"
    SELECTED = "SELECTED"
    OWNER_APPOINTED = "OWNER_APPOINTED"


class OrganizationOrchestratorOpenedKindEnum(StrEnum):
    """Kind of Organization-level subject one advance opened."""

    MOTION = "MOTION"
    SELECTION = "SELECTION"
    OWNER_DECISION = "OWNER_DECISION"


class OrganizationOrchestratorRecallOpenedKindEnum(StrEnum):
    """What an owner request to replace the Orchestrator opened."""

    MOTION = "MOTION"
    OWNER_DECISION = "OWNER_DECISION"


class OrganizationOrchestratorDecidedKindEnum(StrEnum):
    """Kind of Organization-level subject one advance decided."""

    MOTION = "MOTION"
    SELECTION = "SELECTION"


class OrganizationOrchestratorDecidedOutcomeEnum(StrEnum):
    """Outcome one advance decided: REPLACE/RETAINED/VOIDED or SELECTED/NOT_SELECTED/VOIDED."""

    REPLACE = "REPLACE"
    RETAINED = "RETAINED"
    SELECTED = "SELECTED"
    NOT_SELECTED = "NOT_SELECTED"
    VOIDED = "VOIDED"
