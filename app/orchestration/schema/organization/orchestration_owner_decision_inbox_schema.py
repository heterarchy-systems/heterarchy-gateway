"""Strict response contracts for the global open owner-decision Inbox (B6 and G6)."""

from functools import partial
from typing import Annotated, Self
from uuid import UUID

from pydantic import AfterValidator, Field, model_validator

from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationSchema,
)
from app.orchestration.schema.organization.orchestration_organization_governance_recall_schema import (
    OrganizationGovernanceNamedActorSchema,
    OrganizationRecallReviewSchema,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationOwnerDecisionSchema,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_selection_schema import (
    OrchestratorDecisionSchema,
)
from app.orchestration.schema.types.organization_types import (
    NonNegativeOrganizationCount,
    NonNilCanonicalOrganizationUUID,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationOwnerDecisionKindEnum,
    OrganizationOwnerDecisionStateEnum,
    OrganizationStateEnum,
)
from app.shared.types.wire_scalar_types import require_non_blank_str

type NonBlankInboxText = Annotated[
    str,
    Field(min_length=1),
    AfterValidator(partial(require_non_blank_str, label="Inbox display text")),
]


def _effective_decision_id(
    *,
    team_decision: OrganizationOwnerDecisionSchema | None,
    orchestrator_decision: OrchestratorDecisionSchema | None,
) -> UUID:
    """Extract the single decision UUID from a validated decision item.

    Args:
        team_decision: Optional Team owner decision.
        orchestrator_decision: Optional Orchestrator owner decision.
    Return:
        Effective decision UUID.
    """
    if team_decision is not None:
        return team_decision.decision_id
    if orchestrator_decision is None:
        raise ValueError("open decision item must carry a decision")
    return orchestrator_decision.decision_id


def _validate_team_decision_item(
    *,
    team_id: UUID | None,
    team_name: str | None,
    team_decision: OrganizationOwnerDecisionSchema,
    review: OrganizationRecallReviewSchema | None,
    leader: OrganizationGovernanceNamedActorSchema | None,
) -> None:
    """Enforce team-decision pairing invariants from wire §5.2.

    Args:
        team_id: Team UUID on the item.
        team_name: Team name on the item.
        team_decision: Team owner decision payload.
        review: Recall review details, if any.
        leader: Named incumbent leader, if any.
    Return:
        None.
    """
    if team_id is None or team_name is None or not team_name.strip():
        raise ValueError("teamId and non-empty teamName are required for teamDecision")
    if team_decision.state != OrganizationOwnerDecisionStateEnum.OPEN:
        raise ValueError("teamDecision in open decision inbox must have state OPEN")
    is_recall_review = team_decision.kind == OrganizationOwnerDecisionKindEnum.RECALL_REVIEW
    if is_recall_review != (review is not None) or (review is not None) != (leader is not None):
        raise ValueError("review and leader are required if and only if kind is RECALL_REVIEW")
    if review is None or leader is None:
        return
    if review.decision_id != team_decision.decision_id:
        raise ValueError("review.decisionId must match teamDecision.decisionId")
    if leader.participation_id != review.leader_participation_id:
        raise ValueError("leader.participationId must match review.leaderParticipationId")
    if review.leadership_revision != team_decision.leadership_revision_at_open:
        raise ValueError("review.leadershipRevision must match leadershipRevisionAtOpen")


def _validate_open_decision_item(
    *,
    organization: OrganizationSchema,
    team_id: UUID | None,
    team_name: str | None,
    team_decision: OrganizationOwnerDecisionSchema | None,
    review: OrganizationRecallReviewSchema | None,
    leader: OrganizationGovernanceNamedActorSchema | None,
    orchestrator_decision: OrchestratorDecisionSchema | None,
) -> None:
    """Enforce single-item invariants shared by B6 and G6 (wire §5.2).

    Args:
        organization: Embedded Organization record.
        team_id: Team UUID, if team-scoped.
        team_name: Team display name, if team-scoped.
        team_decision: Team owner decision, if team-scoped.
        review: Recall review details, if RECALL_REVIEW.
        leader: Named incumbent leader, if RECALL_REVIEW.
        orchestrator_decision: Orchestrator decision, if orchestrator-scoped.
    Return:
        None.
    """
    if organization.state != OrganizationStateEnum.ACTIVE:
        raise ValueError("open decision organization must be ACTIVE")
    if organization.workspace_id is None:
        raise ValueError("open decision organization must have a non-null workspaceId")
    if organization.workspace_id == organization.organization_id:
        raise ValueError("organization workspaceId must differ from organizationId")
    if (team_decision is not None) == (orchestrator_decision is not None):
        raise ValueError("exactly one of teamDecision or orchestratorDecision must be non-null")
    if team_decision is not None:
        _validate_team_decision_item(
            team_id=team_id,
            team_name=team_name,
            team_decision=team_decision,
            review=review,
            leader=leader,
        )
        return
    if team_id is not None or team_name is not None or review is not None or leader is not None:
        raise ValueError(
            "teamId, teamName, review and leader must be null for orchestratorDecision"
        )
    if (
        orchestrator_decision is None
        or orchestrator_decision.state != OrganizationOwnerDecisionStateEnum.OPEN
    ):
        raise ValueError("orchestratorDecision in open decision inbox must have state OPEN")


def _validate_gateway_project_pair(*, project_id: str | None, project_name: str | None) -> None:
    """Require projectId and projectName to be null together or non-blank together.

    Args:
        project_id: Resolved Console project identifier, or None if orphaned.
        project_name: Resolved Console project display name, or None if orphaned.
    Return:
        None.
    """
    if (project_id is None) != (project_name is None):
        raise ValueError("projectId and projectName must both be null or both be non-null")
    if project_id is not None and not project_id.strip():
        raise ValueError("projectId must not be empty when non-null")
    if project_name is not None and not project_name.strip():
        raise ValueError("projectName must not be empty when non-null")


def _validate_unique_items(*, items: list[OpenOwnerDecisionItemSchema]) -> None:
    """Require unique effective decisionIds across B6 decisions.

    Args:
        items: List of B6 open decision items.
    Return:
        None.
    """
    seen: set[UUID] = set()
    for item in items:
        decision_id = _effective_decision_id(
            team_decision=item.team_decision,
            orchestrator_decision=item.orchestrator_decision,
        )
        if decision_id in seen:
            raise ValueError(f"duplicate decisionId {decision_id} in open owner decisions")
        seen.add(decision_id)


def _validate_inbox_invariants(*, inbox: OwnerDecisionInboxResponse) -> None:
    """Enforce closed-decoder G6 invariants from wire §5.3.

    Args:
        inbox: Full G6 owner decision inbox response.
    Return:
        None.
    """
    if inbox.total_count != len(inbox.decisions):
        raise ValueError("totalCount must equal len(decisions)")

    project_by_id: dict[str, ProjectOpenDecisionCountSchema] = {}
    workspace_ids: set[UUID] = set()
    for entry in inbox.by_project:
        if entry.project_id in project_by_id:
            raise ValueError(f"duplicate projectId {entry.project_id} in byProject")
        project_by_id[entry.project_id] = entry
        workspace_ids.add(entry.workspace_id)

    seen_decisions: set[UUID] = set()
    counts_by_workspace: dict[UUID, int] = {}
    for item in inbox.decisions:
        decision_id = _effective_decision_id(
            team_decision=item.team_decision,
            orchestrator_decision=item.orchestrator_decision,
        )
        if decision_id in seen_decisions:
            raise ValueError(f"duplicate decisionId {decision_id} in owner decision inbox")
        seen_decisions.add(decision_id)

        item_ws = item.organization.workspace_id
        if item_ws is None:
            raise ValueError("inbox decision organization must have a non-null workspaceId")
        counts_by_workspace[item_ws] = counts_by_workspace.get(item_ws, 0) + 1
        if item.project_id is None:
            if item_ws in workspace_ids:
                raise ValueError("orphan decision workspaceId must not appear in byProject")
        else:
            project_entry = project_by_id.get(item.project_id)
            if project_entry is None or project_entry.workspace_id != item_ws:
                raise ValueError(
                    "decision projectId must match a byProject entry with same workspaceId"
                )

    for entry in inbox.by_project:
        expected = counts_by_workspace.get(entry.workspace_id, 0)
        if entry.open_decision_count != expected:
            raise ValueError("byProject openDecisionCount must match workspace decision count")


class OpenOwnerDecisionItemSchema(StrictSchemaModel):
    """One OPEN owner decision returned by backend B6."""

    organization: Annotated[
        OrganizationSchema,
        Field(description="ACTIVE linked Organization owning this decision."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Team UUID for a Team decision, else null."),
    ]
    team_name: Annotated[
        str | None,
        Field(alias="teamName", description="Non-empty Team name for a Team decision, else null."),
    ]
    team_decision: Annotated[
        OrganizationOwnerDecisionSchema | None,
        Field(alias="teamDecision", description="OPEN Team owner decision, else null."),
    ]
    review: Annotated[
        OrganizationRecallReviewSchema | None,
        Field(description="Recall review cause, set iff teamDecision.kind is RECALL_REVIEW."),
    ]
    leader: Annotated[
        OrganizationGovernanceNamedActorSchema | None,
        Field(description="Incumbent Team Leader, set iff teamDecision.kind is RECALL_REVIEW."),
    ]
    orchestrator_decision: Annotated[
        OrchestratorDecisionSchema | None,
        Field(
            alias="orchestratorDecision",
            description="OPEN Orchestrator owner decision, else null.",
        ),
    ]

    @model_validator(mode="after")
    def validate_item_invariants(self) -> Self:
        """Enforce single-item organization, team, and recall-review pairing invariants.

        Args:
            None.
        Return:
            Validated open owner decision item.
        """
        _validate_open_decision_item(
            organization=self.organization,
            team_id=self.team_id,
            team_name=self.team_name,
            team_decision=self.team_decision,
            review=self.review,
            leader=self.leader,
            orchestrator_decision=self.orchestrator_decision,
        )
        result = self
        return result


class OpenOwnerDecisionsResponse(StrictSchemaModel):
    """Backend B6 batch read of all OPEN owner decisions across ACTIVE linked Organizations."""

    decisions: Annotated[
        list[OpenOwnerDecisionItemSchema],
        Field(description="OPEN governance owner decisions, oldest first."),
    ]

    @model_validator(mode="after")
    def validate_unique_decisions(self) -> Self:
        """Require each effective decisionId to appear at most once.

        Args:
            None.
        Return:
            Validated open owner decisions response.
        """
        _validate_unique_items(items=self.decisions)
        result = self
        return result


class ProjectOpenDecisionCountSchema(StrictSchemaModel):
    """Per-project workspace decision count and local schedule attention count."""

    project_id: Annotated[
        NonBlankInboxText,
        Field(alias="projectId", description="Exact Console project identifier."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(
            alias="workspaceId",
            description="Canonical lowercase workspace UUID resolved from the project.",
        ),
    ]
    open_decision_count: Annotated[
        NonNegativeOrganizationCount,
        Field(
            alias="openDecisionCount",
            description="Count of OPEN governance decisions in this project's workspace.",
        ),
    ]
    schedule_attention_count: Annotated[
        NonNegativeOrganizationCount,
        Field(
            alias="scheduleAttentionCount",
            description=(
                "Per-project count of pending_ceo_approval schedules plus "
                "dispatch_unknown occurrences."
            ),
        ),
    ]


class GatewayOpenOwnerDecisionItemSchema(StrictSchemaModel):
    """One OPEN owner decision enriched with its resolved Console project (or null if orphaned)."""

    project_id: Annotated[
        str | None,
        Field(
            alias="projectId",
            description="Earliest-created matching Console project id, or null if orphaned.",
        ),
    ]
    project_name: Annotated[
        str | None,
        Field(
            alias="projectName",
            description="Console project display name when projectId is set, else null.",
        ),
    ]
    organization: Annotated[
        OrganizationSchema,
        Field(description="ACTIVE linked Organization owning this decision."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Team UUID for a Team decision, else null."),
    ]
    team_name: Annotated[
        str | None,
        Field(alias="teamName", description="Non-empty Team name for a Team decision, else null."),
    ]
    team_decision: Annotated[
        OrganizationOwnerDecisionSchema | None,
        Field(alias="teamDecision", description="OPEN Team owner decision, else null."),
    ]
    review: Annotated[
        OrganizationRecallReviewSchema | None,
        Field(description="Recall review cause, set iff teamDecision.kind is RECALL_REVIEW."),
    ]
    leader: Annotated[
        OrganizationGovernanceNamedActorSchema | None,
        Field(description="Incumbent Team Leader, set iff teamDecision.kind is RECALL_REVIEW."),
    ]
    orchestrator_decision: Annotated[
        OrchestratorDecisionSchema | None,
        Field(
            alias="orchestratorDecision",
            description="OPEN Orchestrator owner decision, else null.",
        ),
    ]

    @model_validator(mode="after")
    def validate_gateway_item_invariants(self) -> Self:
        """Enforce open-decision invariants and non-empty projectId/projectName pairing.

        Args:
            None.
        Return:
            Validated Gateway open owner decision item.
        """
        _validate_gateway_project_pair(
            project_id=self.project_id,
            project_name=self.project_name,
        )
        _validate_open_decision_item(
            organization=self.organization,
            team_id=self.team_id,
            team_name=self.team_name,
            team_decision=self.team_decision,
            review=self.review,
            leader=self.leader,
            orchestrator_decision=self.orchestrator_decision,
        )
        result = self
        return result


class OwnerDecisionInboxResponse(StrictSchemaModel):
    """Gateway G6 global owner decision inbox joined with Console projects and schedule attention."""

    total_count: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="totalCount", description="Total number of OPEN owner decisions."),
    ]
    by_project: Annotated[
        list[ProjectOpenDecisionCountSchema],
        Field(
            alias="byProject",
            description="Per-project open decision and schedule attention counts.",
        ),
    ]
    decisions: Annotated[
        list[GatewayOpenOwnerDecisionItemSchema],
        Field(description="OPEN owner decisions enriched with Console project metadata."),
    ]

    @model_validator(mode="after")
    def validate_inbox_invariants(self) -> Self:
        """Enforce closed-decoder count partition, project uniqueness, and workspace matching.

        Args:
            None.
        Return:
            Validated global owner decision inbox response.
        """
        _validate_inbox_invariants(inbox=self)
        result = self
        return result
