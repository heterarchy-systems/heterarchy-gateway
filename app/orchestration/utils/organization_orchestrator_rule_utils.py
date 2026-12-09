"""Single-response wire rules shared by Organization-level governance records and summaries."""

from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationOwnerDecisionStateEnum,
    OrganizationSuccessorSelectionOutcomeEnum,
)
from app.shared.ingredient_element.orchestration.organization_orchestrator_enums import (
    OrganizationOrchestratorDecidedKindEnum,
    OrganizationOrchestratorDecidedOutcomeEnum,
    OrganizationOrchestratorDecisionCauseEnum,
    OrganizationOrchestratorDecisionKindEnum,
    OrganizationOrchestratorNotSelectedReasonEnum,
    OrganizationOrchestratorResolutionEnum,
)

_CAUSES: dict[
    OrganizationOrchestratorDecisionKindEnum, tuple[OrganizationOrchestratorDecisionCauseEnum, ...]
] = {
    OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_REVIEW: (
        OrganizationOrchestratorDecisionCauseEnum.RETAINED_BEFORE,
        OrganizationOrchestratorDecisionCauseEnum.TOO_FEW_LEADERS,
    ),
    OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_APPOINTMENT: (
        OrganizationOrchestratorDecisionCauseEnum.NO_DISINTERESTED_VERIFIER,
    ),
    OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_SELECTION_STALLED: (
        OrganizationOrchestratorDecisionCauseEnum.FAILED_ROUNDS,
        OrganizationOrchestratorDecisionCauseEnum.NO_CANDIDATE,
    ),
}
_RESOLUTIONS: dict[
    OrganizationOrchestratorDecisionKindEnum, tuple[OrganizationOrchestratorResolutionEnum, ...]
] = {
    OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_REVIEW: (
        OrganizationOrchestratorResolutionEnum.KEEP,
        OrganizationOrchestratorResolutionEnum.REPLACE,
    ),
    OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_APPOINTMENT: (
        OrganizationOrchestratorResolutionEnum.APPOINT,
        OrganizationOrchestratorResolutionEnum.KEEP_CURRENT,
    ),
    OrganizationOrchestratorDecisionKindEnum.ORCHESTRATOR_SELECTION_STALLED: (
        OrganizationOrchestratorResolutionEnum.RETRY,
        OrganizationOrchestratorResolutionEnum.KEEP_CURRENT,
    ),
}
_RETENTION_RESOLUTIONS = (
    OrganizationOrchestratorResolutionEnum.KEEP,
    OrganizationOrchestratorResolutionEnum.KEEP_CURRENT,
)
_UNCOUNTED_ROUND_REASONS = (
    OrganizationOrchestratorNotSelectedReasonEnum.REFERRED_TO_OWNER,
    OrganizationOrchestratorNotSelectedReasonEnum.CANDIDATES_DROPPED,
)
_DECIDED_OUTCOMES: dict[
    OrganizationOrchestratorDecidedKindEnum, tuple[OrganizationOrchestratorDecidedOutcomeEnum, ...]
] = {
    OrganizationOrchestratorDecidedKindEnum.MOTION: (
        OrganizationOrchestratorDecidedOutcomeEnum.REPLACE,
        OrganizationOrchestratorDecidedOutcomeEnum.RETAINED,
        OrganizationOrchestratorDecidedOutcomeEnum.VOIDED,
    ),
    OrganizationOrchestratorDecidedKindEnum.SELECTION: (
        OrganizationOrchestratorDecidedOutcomeEnum.SELECTED,
        OrganizationOrchestratorDecidedOutcomeEnum.NOT_SELECTED,
        OrganizationOrchestratorDecidedOutcomeEnum.VOIDED,
    ),
}


def require_decision_table(
    *,
    kind: OrganizationOrchestratorDecisionKindEnum,
    cause: OrganizationOrchestratorDecisionCauseEnum,
    resolutions: list[OrganizationOrchestratorResolutionEnum],
) -> None:
    """Keep a decision's cause and every named resolution within its kind's row of the table.

    Args:
        kind: Decision kind.
        cause: Decision cause.
        resolutions: Applied and allowed resolutions the record names.
    Return:
        None.
    """
    if cause not in _CAUSES[kind]:
        raise ValueError(f"cause {cause} does not belong to decision kind {kind}")
    if not set(resolutions) <= set(_RESOLUTIONS[kind]):
        raise ValueError(f"resolutions {resolutions} are not allowed for decision kind {kind}")


def require_retention_rule(
    *,
    state: OrganizationOwnerDecisionStateEnum,
    resolution: OrganizationOrchestratorResolutionEnum | None,
    cause: OrganizationOrchestratorDecisionCauseEnum,
    counts_as_retention: bool | None,
) -> None:
    """Set countsAsRetention exactly for a KEEP or KEEP_CURRENT resolution, false for too few leaders.

    Args:
        state: Decision state.
        resolution: Applied resolution, if any.
        cause: Decision cause.
        counts_as_retention: Whether the answer retained the Orchestrator for signal purposes.
    Return:
        None.
    """
    kept = state == OrganizationOwnerDecisionStateEnum.RESOLVED and resolution in (
        _RETENTION_RESOLUTIONS
    )
    if kept != (counts_as_retention is not None):
        raise ValueError("countsAsRetention is set if and only if resolved as KEEP or KEEP_CURRENT")
    counts = cause != OrganizationOrchestratorDecisionCauseEnum.TOO_FEW_LEADERS
    if counts_as_retention is not None and counts_as_retention != counts:
        raise ValueError("countsAsRetention is false exactly for cause TOO_FEW_LEADERS")


def require_uncounted_round(
    *,
    outcome: OrganizationSuccessorSelectionOutcomeEnum | None,
    not_selected_reason: OrganizationOrchestratorNotSelectedReasonEnum | None,
    counts_as_failed_round: bool | None,
) -> None:
    """Keep a VOIDED, owner-referred or dropped-candidates round out of the failed-round count.

    Args:
        outcome: Selection outcome, if closed.
        not_selected_reason: Why nobody was selected, if NOT_SELECTED.
        counts_as_failed_round: Whether the round counts as failed.
    Return:
        None.
    """
    uncounted = (
        outcome == OrganizationSuccessorSelectionOutcomeEnum.VOIDED
        or not_selected_reason in _UNCOUNTED_ROUND_REASONS
    )
    if uncounted and counts_as_failed_round is not False:
        raise ValueError(
            "a VOIDED, REFERRED_TO_OWNER or CANDIDATES_DROPPED round is not a failed round"
        )


def require_decided_outcome(
    *,
    kind: OrganizationOrchestratorDecidedKindEnum,
    outcome: OrganizationOrchestratorDecidedOutcomeEnum,
) -> None:
    """Keep a decided outcome within its kind's list.

    Args:
        kind: Decided subject kind.
        outcome: Decided outcome.
    Return:
        None.
    """
    if outcome not in _DECIDED_OUTCOMES[kind]:
        raise ValueError(f"outcome {outcome} does not belong to decided kind {kind}")
