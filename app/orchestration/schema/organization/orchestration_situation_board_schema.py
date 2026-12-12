"""Strict closed response contracts for the Situation Board (B7 and G7)."""

from collections.abc import Sequence
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    NonNegativeOrganizationCount,
    NonNilCanonicalOrganizationUUID,
)
from app.orchestration.schema.types.situation_board_types import (
    BackendSituationBoardItemKind,
    BackendSituationBoardUpcomingKind,
    GatewaySituationBoardItemKind,
    GatewaySituationBoardUpcomingKind,
    NonBlankSituationBoardText,
    SituationBoardBucket,
    SituationBoardDrillDownTarget,
    SituationBoardWaitReason,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.situation_board_enums import (
    SituationBoardBucketEnum,
    SituationBoardBudgetEnum,
    SituationBoardDrillDownTargetEnum,
    SituationBoardWaitReasonEnum,
)

_BUCKET_RANK: dict[SituationBoardBucketEnum, int] = {
    SituationBoardBucketEnum.NEEDS_OWNER: 0,
    SituationBoardBucketEnum.READY_FOR_REVIEW: 1,
    SituationBoardBucketEnum.IN_PROGRESS: 2,
    SituationBoardBucketEnum.BLOCKED: 3,
    SituationBoardBucketEnum.COMPLETED: 4,
}


def situation_board_item_sort_key(
    *,
    bucket: SituationBoardBucketEnum,
    waiting_owner_since_ms: int | None,
    started_at_ms: int,
    last_activity_at_ms: int,
    item_id: str,
) -> tuple[int, int, int, str]:
    """Compute the canonical wire-order sort key for one Situation Board item.

    Args:
        bucket: Canonical situation board bucket.
        waiting_owner_since_ms: Non-null timestamp for NEEDS_OWNER / OWNER_SETTLEMENT items.
        started_at_ms: Item start timestamp in Unix milliseconds.
        last_activity_at_ms: Item latest activity timestamp in Unix milliseconds.
        item_id: Unique situation board item identifier.
    Return:
        Deterministic 4-tuple ordering key matching wire-project-first-p3.md §5.
    """
    rank = _BUCKET_RANK[bucket]
    if bucket == SituationBoardBucketEnum.NEEDS_OWNER:
        if waiting_owner_since_ms is None:
            raise ValueError("NEEDS_OWNER item must carry waitingOwnerSinceMs")
        return (rank, waiting_owner_since_ms, started_at_ms, item_id)
    if bucket == SituationBoardBucketEnum.COMPLETED:
        return (rank, -last_activity_at_ms, 0, item_id)
    return (rank, started_at_ms, 0, item_id)


def _validate_nullable_pair(
    *,
    first: UUID | str | None,
    second: str | None,
    pair_label: str,
) -> None:
    """Require two correlated optional fields to be null together or non-null together.

    Args:
        first: First optional field value.
        second: Second optional field value.
        pair_label: Human-readable field pair name for error diagnostics.
    Return:
        None.
    """
    if (first is None) != (second is None):
        raise ValueError(f"{pair_label} must both be null or both be non-null")


def _validate_drill_down(*, drill_down: SituationBoardDrillDownSchema) -> None:
    """Enforce target-specific non-null identifier invariants on a drill-down payload.

    Args:
        drill_down: Drill-down target schema instance.
    Return:
        None.
    """
    target = SituationBoardDrillDownTargetEnum(drill_down.target)
    if target == SituationBoardDrillDownTargetEnum.DAG_RUN and drill_down.dag_run_id is None:
        raise ValueError("drillDown.dagRunId is required when target is DAG_RUN")
    if (
        target == SituationBoardDrillDownTargetEnum.GOVERNANCE
        and drill_down.organization_id is None
    ):
        raise ValueError("drillDown.organizationId is required when target is GOVERNANCE")
    if (
        target == SituationBoardDrillDownTargetEnum.DECISION_INBOX
        and drill_down.organization_id is None
    ):
        raise ValueError("drillDown.organizationId is required when target is DECISION_INBOX")
    if (
        target == SituationBoardDrillDownTargetEnum.DECISION_INBOX
        and drill_down.decision_id is None
    ):
        raise ValueError("drillDown.decisionId is required when target is DECISION_INBOX")
    if target == SituationBoardDrillDownTargetEnum.MISSION and (
        drill_down.organization_id is None
        or drill_down.team_id is None
        or drill_down.mission_id is None
    ):
        raise ValueError(
            "drillDown.organizationId, teamId, and missionId are required when target is MISSION"
        )
    if (
        target == SituationBoardDrillDownTargetEnum.DISCUSSION
        and drill_down.discussion_session_id is None
    ):
        raise ValueError("drillDown.discussionSessionId is required when target is DISCUSSION")
    if target == SituationBoardDrillDownTargetEnum.SCHEDULE and drill_down.schedule_id is None:
        raise ValueError("drillDown.scheduleId is required when target is SCHEDULE")


def _validate_board_item(
    *,
    bucket: SituationBoardBucketEnum,
    wait_reason: SituationBoardWaitReasonEnum,
    team_id: UUID | None,
    team_name: str | None,
    started_at_ms: int,
    waiting_owner_since_ms: int | None,
    last_activity_at_ms: int,
    drill_down: SituationBoardDrillDownSchema,
    forbid_schedule_target: bool,
) -> None:
    """Enforce single-item invariants shared by B7 and G7 Situation Board items.

    Args:
        bucket: Item bucket.
        wait_reason: Item wait reason.
        team_id: Optional Team UUID.
        team_name: Optional Team display name.
        started_at_ms: Subject start timestamp in Unix milliseconds.
        waiting_owner_since_ms: Optional owner wait timestamp in Unix milliseconds.
        last_activity_at_ms: Latest subject activity timestamp in Unix milliseconds.
        drill_down: Validated drill-down target.
        forbid_schedule_target: When true (B7), reject SCHEDULE drill-down targets.
    Return:
        None.
    """
    _validate_nullable_pair(first=team_id, second=team_name, pair_label="teamId and teamName")
    if last_activity_at_ms < started_at_ms:
        raise ValueError("lastActivityAtMs must be >= startedAtMs")
    expects_waiting_owner = bucket == SituationBoardBucketEnum.NEEDS_OWNER or (
        bucket == SituationBoardBucketEnum.READY_FOR_REVIEW
        and wait_reason == SituationBoardWaitReasonEnum.OWNER_SETTLEMENT
    )
    if (waiting_owner_since_ms is not None) != expects_waiting_owner:
        raise ValueError(
            "waitingOwnerSinceMs must be non-null iff bucket is NEEDS_OWNER "
            "or (bucket is READY_FOR_REVIEW and waitReason is OWNER_SETTLEMENT)"
        )
    if (
        forbid_schedule_target
        and SituationBoardDrillDownTargetEnum(drill_down.target)
        == SituationBoardDrillDownTargetEnum.SCHEDULE
    ):
        raise ValueError("Backend B7 situation board items must not target SCHEDULE")


def _validate_board_invariants(
    *,
    organization_id: UUID | None,
    organization_name: str | None,
    counts: SituationBoardBucketCountsSchema,
    items: Sequence[BackendSituationBoardItemSchema | GatewaySituationBoardItemSchema],
    upcoming: Sequence[
        BackendSituationBoardUpcomingItemSchema | GatewaySituationBoardUpcomingItemSchema
    ],
) -> None:
    """Enforce root-level single-response invariants from wire-project-first-p3.md §5.

    Args:
        organization_id: Optional linked ACTIVE Organization UUID.
        organization_name: Optional linked ACTIVE Organization display name.
        counts: Declared bucket count histogram.
        items: Ordered Situation Board items.
        upcoming: Ordered upcoming deadlines/runs.
    Return:
        None.
    """
    _validate_nullable_pair(
        first=organization_id,
        second=organization_name,
        pair_label="organizationId and organizationName",
    )
    seen_item_ids: set[str] = set()
    histogram: dict[SituationBoardBucketEnum, int] = {
        SituationBoardBucketEnum.NEEDS_OWNER: 0,
        SituationBoardBucketEnum.READY_FOR_REVIEW: 0,
        SituationBoardBucketEnum.IN_PROGRESS: 0,
        SituationBoardBucketEnum.BLOCKED: 0,
        SituationBoardBucketEnum.COMPLETED: 0,
    }
    previous_item_key: tuple[int, int, int, str] | None = None
    for item in items:
        if item.item_id in seen_item_ids:
            raise ValueError(f"duplicate itemId '{item.item_id}' in situation board items")
        seen_item_ids.add(item.item_id)
        bucket = SituationBoardBucketEnum(item.bucket)
        histogram[bucket] += 1
        current_item_key = situation_board_item_sort_key(
            bucket=bucket,
            waiting_owner_since_ms=item.waiting_owner_since_ms,
            started_at_ms=item.started_at_ms,
            last_activity_at_ms=item.last_activity_at_ms,
            item_id=item.item_id,
        )
        if previous_item_key is not None and current_item_key <= previous_item_key:
            raise ValueError("situation board items must be in canonical wire order")
        previous_item_key = current_item_key

    declared_counts = (
        counts.needs_owner,
        counts.ready_for_review,
        counts.in_progress,
        counts.blocked,
        counts.completed,
    )
    expected_counts = (
        histogram[SituationBoardBucketEnum.NEEDS_OWNER],
        histogram[SituationBoardBucketEnum.READY_FOR_REVIEW],
        histogram[SituationBoardBucketEnum.IN_PROGRESS],
        histogram[SituationBoardBucketEnum.BLOCKED],
        histogram[SituationBoardBucketEnum.COMPLETED],
    )
    if declared_counts != expected_counts:
        raise ValueError("situation board counts must match exact histogram of items[].bucket")

    seen_event_ids: set[str] = set()
    previous_event_key: tuple[int, str] | None = None
    for event in upcoming:
        if event.event_id in seen_event_ids:
            raise ValueError(f"duplicate eventId '{event.event_id}' in situation board upcoming")
        seen_event_ids.add(event.event_id)
        if event.item_id is not None and event.item_id not in seen_item_ids:
            raise ValueError(
                f"upcoming event '{event.event_id}' references unknown itemId '{event.item_id}'"
            )
        current_event_key = (event.due_at_ms, event.event_id)
        if previous_event_key is not None and current_event_key <= previous_event_key:
            raise ValueError("situation board upcoming must be ordered by (dueAtMs ASC, eventId)")
        previous_event_key = current_event_key


class SituationBoardBucketCountsSchema(StrictSchemaModel):
    """Exact bucket count histogram across Situation Board items."""

    needs_owner: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="needsOwner", description="Count of items in NEEDS_OWNER."),
    ]
    ready_for_review: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="readyForReview", description="Count of items in READY_FOR_REVIEW."),
    ]
    in_progress: Annotated[
        NonNegativeOrganizationCount,
        Field(alias="inProgress", description="Count of items in IN_PROGRESS."),
    ]
    blocked: Annotated[
        NonNegativeOrganizationCount,
        Field(description="Count of items in BLOCKED."),
    ]
    completed: Annotated[
        NonNegativeOrganizationCount,
        Field(description="Count of items in COMPLETED."),
    ]


class SituationBoardDrillDownSchema(StrictSchemaModel):
    """Closed navigation target payload for opening one Situation Board item."""

    target: Annotated[
        SituationBoardDrillDownTarget,
        Field(description="Target view kind for drill-down navigation."),
    ]
    dag_run_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="dagRunId", description="DAG run UUID when target is DAG_RUN, else null."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="organizationId",
            description="Organization UUID for GOVERNANCE, DECISION_INBOX, MISSION, or schedule.",
        ),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Team UUID when scoped to a Team, else null."),
    ]
    decision_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="decisionId",
            description="Owner decision UUID for governance decision drill-downs, else null.",
        ),
    ]
    mission_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="missionId", description="Mission UUID when target is MISSION, else null."),
    ]
    discussion_session_id: Annotated[
        NonBlankSituationBoardText | None,
        Field(
            alias="discussionSessionId",
            description="Discussion session id when target is DISCUSSION, else null.",
        ),
    ]
    schedule_id: Annotated[
        NonBlankSituationBoardText | None,
        Field(alias="scheduleId", description="Schedule id when target is SCHEDULE, else null."),
    ]

    @model_validator(mode="after")
    def validate_drill_down_target(self) -> Self:
        """Enforce required non-null identifier fields for the declared drill-down target.

        Args:
            None.
        Return:
            Validated SituationBoardDrillDownSchema.
        """
        _validate_drill_down(drill_down=self)
        result = self
        return result


class BackendSituationBoardItemSchema(StrictSchemaModel):
    """One Situation Board item returned by Orchestration B7 (SCHEDULE forbidden)."""

    item_id: Annotated[
        NonBlankSituationBoardText,
        Field(alias="itemId", description="Unique prefixed item identifier within items[]."),
    ]
    kind: Annotated[
        BackendSituationBoardItemKind,
        Field(description="Backend-owned Situation Board subject kind."),
    ]
    bucket: Annotated[
        SituationBoardBucket,
        Field(description="Server-classified Situation Board bucket."),
    ]
    wait_reason: Annotated[
        SituationBoardWaitReason,
        Field(alias="waitReason", description="Server-classified wait reason token."),
    ]
    title: Annotated[
        NonBlankSituationBoardText,
        Field(description="Human-readable subject title."),
    ]
    state_label: Annotated[
        NonBlankSituationBoardText,
        Field(alias="stateLabel", description="Canonical domain state or phase token."),
    ]
    status_detail: Annotated[
        str | None,
        Field(alias="statusDetail", description="Grounded supplementary detail, or null."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Team UUID iff teamName is non-null, else null."),
    ]
    team_name: Annotated[
        NonBlankSituationBoardText | None,
        Field(alias="teamName", description="Team display name iff teamId is non-null, else null."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="organizationId", description="Linked Organization UUID when applicable."),
    ]
    subject_id: Annotated[
        NonBlankSituationBoardText,
        Field(alias="subjectId", description="Canonical domain entity identifier."),
    ]
    artifact_hint: Annotated[
        str | None,
        Field(alias="artifactHint", description="Short grounded artifact reference, or null."),
    ]
    started_at_ms: Annotated[
        TimestampMs,
        Field(alias="startedAtMs", description="Subject start timestamp in Unix milliseconds."),
    ]
    waiting_owner_since_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="waitingOwnerSinceMs",
            description="Owner wait timestamp when waiting on owner, else null.",
        ),
    ]
    last_activity_at_ms: Annotated[
        TimestampMs,
        Field(
            alias="lastActivityAtMs",
            description="Latest subject activity timestamp (>= startedAtMs).",
        ),
    ]
    next_deadline_at_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="nextDeadlineAtMs",
            description="Active phase deadline or next run timestamp, or null.",
        ),
    ]
    drill_down: Annotated[
        SituationBoardDrillDownSchema,
        Field(alias="drillDown", description="Closed drill-down navigation target."),
    ]

    @model_validator(mode="after")
    def validate_backend_item(self) -> Self:
        """Enforce single-item clock, pairing, and B7-scope invariants.

        Args:
            None.
        Return:
            Validated BackendSituationBoardItemSchema.
        """
        _validate_board_item(
            bucket=SituationBoardBucketEnum(self.bucket),
            wait_reason=SituationBoardWaitReasonEnum(self.wait_reason),
            team_id=self.team_id,
            team_name=self.team_name,
            started_at_ms=self.started_at_ms,
            waiting_owner_since_ms=self.waiting_owner_since_ms,
            last_activity_at_ms=self.last_activity_at_ms,
            drill_down=self.drill_down,
            forbid_schedule_target=True,
        )
        result = self
        return result


class GatewaySituationBoardItemSchema(StrictSchemaModel):
    """One Situation Board item returned by Gateway G7 (includes SCHEDULE)."""

    item_id: Annotated[
        NonBlankSituationBoardText,
        Field(alias="itemId", description="Unique prefixed item identifier within items[]."),
    ]
    kind: Annotated[
        GatewaySituationBoardItemKind,
        Field(description="Gateway Situation Board subject kind."),
    ]
    bucket: Annotated[
        SituationBoardBucket,
        Field(description="Server-classified Situation Board bucket."),
    ]
    wait_reason: Annotated[
        SituationBoardWaitReason,
        Field(alias="waitReason", description="Server-classified wait reason token."),
    ]
    title: Annotated[
        NonBlankSituationBoardText,
        Field(description="Human-readable subject title."),
    ]
    state_label: Annotated[
        NonBlankSituationBoardText,
        Field(alias="stateLabel", description="Canonical domain state or phase token."),
    ]
    status_detail: Annotated[
        str | None,
        Field(alias="statusDetail", description="Grounded supplementary detail, or null."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Team UUID iff teamName is non-null, else null."),
    ]
    team_name: Annotated[
        NonBlankSituationBoardText | None,
        Field(alias="teamName", description="Team display name iff teamId is non-null, else null."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="organizationId", description="Linked Organization UUID when applicable."),
    ]
    subject_id: Annotated[
        NonBlankSituationBoardText,
        Field(alias="subjectId", description="Canonical domain entity identifier."),
    ]
    artifact_hint: Annotated[
        str | None,
        Field(alias="artifactHint", description="Short grounded artifact reference, or null."),
    ]
    started_at_ms: Annotated[
        TimestampMs,
        Field(alias="startedAtMs", description="Subject start timestamp in Unix milliseconds."),
    ]
    waiting_owner_since_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="waitingOwnerSinceMs",
            description="Owner wait timestamp when waiting on owner, else null.",
        ),
    ]
    last_activity_at_ms: Annotated[
        TimestampMs,
        Field(
            alias="lastActivityAtMs",
            description="Latest subject activity timestamp (>= startedAtMs).",
        ),
    ]
    next_deadline_at_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="nextDeadlineAtMs",
            description="Active phase deadline or next run timestamp, or null.",
        ),
    ]
    drill_down: Annotated[
        SituationBoardDrillDownSchema,
        Field(alias="drillDown", description="Closed drill-down navigation target."),
    ]

    @model_validator(mode="after")
    def validate_gateway_item(self) -> Self:
        """Enforce single-item clock and pairing invariants on a G7 item.

        Args:
            None.
        Return:
            Validated GatewaySituationBoardItemSchema.
        """
        _validate_board_item(
            bucket=SituationBoardBucketEnum(self.bucket),
            wait_reason=SituationBoardWaitReasonEnum(self.wait_reason),
            team_id=self.team_id,
            team_name=self.team_name,
            started_at_ms=self.started_at_ms,
            waiting_owner_since_ms=self.waiting_owner_since_ms,
            last_activity_at_ms=self.last_activity_at_ms,
            drill_down=self.drill_down,
            forbid_schedule_target=False,
        )
        result = self
        return result


class BackendSituationBoardUpcomingItemSchema(StrictSchemaModel):
    """One upcoming deadline returned by Orchestration B7 (SCHEDULE_NEXT_RUN forbidden)."""

    event_id: Annotated[
        NonBlankSituationBoardText,
        Field(alias="eventId", description="Unique upcoming event identifier."),
    ]
    kind: Annotated[
        BackendSituationBoardUpcomingKind,
        Field(description="Backend-owned upcoming deadline kind."),
    ]
    title: Annotated[
        NonBlankSituationBoardText,
        Field(description="Human-readable upcoming event title."),
    ]
    due_at_ms: Annotated[
        TimestampMs,
        Field(alias="dueAtMs", description="Deadline timestamp in Unix milliseconds."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Team UUID iff teamName is non-null, else null."),
    ]
    team_name: Annotated[
        NonBlankSituationBoardText | None,
        Field(alias="teamName", description="Team display name iff teamId is non-null, else null."),
    ]
    item_id: Annotated[
        NonBlankSituationBoardText | None,
        Field(
            alias="itemId",
            description="Matching SituationBoardItem.itemId if present on board, else null.",
        ),
    ]

    @model_validator(mode="after")
    def validate_backend_upcoming_team(self) -> Self:
        """Require teamId and teamName to be null together or non-null together.

        Args:
            None.
        Return:
            Validated BackendSituationBoardUpcomingItemSchema.
        """
        _validate_nullable_pair(
            first=self.team_id,
            second=self.team_name,
            pair_label="teamId and teamName",
        )
        result = self
        return result


class GatewaySituationBoardUpcomingItemSchema(StrictSchemaModel):
    """One upcoming event returned by Gateway G7 (includes SCHEDULE_NEXT_RUN)."""

    event_id: Annotated[
        NonBlankSituationBoardText,
        Field(alias="eventId", description="Unique upcoming event identifier."),
    ]
    kind: Annotated[
        GatewaySituationBoardUpcomingKind,
        Field(description="Gateway upcoming event kind."),
    ]
    title: Annotated[
        NonBlankSituationBoardText,
        Field(description="Human-readable upcoming event title."),
    ]
    due_at_ms: Annotated[
        TimestampMs,
        Field(
            alias="dueAtMs",
            description="Deadline or next scheduled run timestamp in Unix milliseconds.",
        ),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Team UUID iff teamName is non-null, else null."),
    ]
    team_name: Annotated[
        NonBlankSituationBoardText | None,
        Field(alias="teamName", description="Team display name iff teamId is non-null, else null."),
    ]
    item_id: Annotated[
        NonBlankSituationBoardText | None,
        Field(
            alias="itemId",
            description="Matching SituationBoardItem.itemId if present on board, else null.",
        ),
    ]

    @model_validator(mode="after")
    def validate_gateway_upcoming_team(self) -> Self:
        """Require teamId and teamName to be null together or non-null together.

        Args:
            None.
        Return:
            Validated GatewaySituationBoardUpcomingItemSchema.
        """
        _validate_nullable_pair(
            first=self.team_id,
            second=self.team_name,
            pair_label="teamId and teamName",
        )
        result = self
        return result


class WorkspaceSituationBoardResponse(StrictSchemaModel):
    """Backend B7 read-only workspace Situation Board snapshot."""

    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Canonical Orchestration workspace UUID."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="organizationId",
            description="Linked ACTIVE Organization UUID, or null when unlinked.",
        ),
    ]
    organization_name: Annotated[
        NonBlankSituationBoardText | None,
        Field(
            alias="organizationName",
            description="Linked ACTIVE Organization display name, or null when unlinked.",
        ),
    ]
    generated_at_ms: Annotated[
        TimestampMs,
        Field(alias="generatedAtMs", description="Snapshot generation time in Unix milliseconds."),
    ]
    counts: Annotated[
        SituationBoardBucketCountsSchema,
        Field(description="Exact bucket count histogram across items[]."),
    ]
    items: Annotated[
        list[BackendSituationBoardItemSchema],
        Field(description="Canonically ordered backend Situation Board items."),
    ]
    upcoming: Annotated[
        list[BackendSituationBoardUpcomingItemSchema],
        Field(
            max_length=int(SituationBoardBudgetEnum.MAX_UPCOMING_ITEMS),
            description="Bounded upcoming deadlines ordered by (dueAtMs ASC, eventId ASC).",
        ),
    ]

    @model_validator(mode="after")
    def validate_workspace_board(self) -> Self:
        """Enforce all B7 single-response invariants from wire-project-first-p3.md §5.

        Args:
            None.
        Return:
            Validated WorkspaceSituationBoardResponse.
        """
        _validate_board_invariants(
            organization_id=self.organization_id,
            organization_name=self.organization_name,
            counts=self.counts,
            items=self.items,
            upcoming=self.upcoming,
        )
        result = self
        return result


class ProjectSituationBoardResponse(StrictSchemaModel):
    """Gateway G7 project-scoped Situation Board merging B7 and Console schedules."""

    project_id: Annotated[
        NonBlankSituationBoardText,
        Field(alias="projectId", description="Exact Console project identifier."),
    ]
    project_name: Annotated[
        NonBlankSituationBoardText,
        Field(alias="projectName", description="Console project display name."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Resolved canonical Orchestration workspace UUID."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="organizationId",
            description="Linked ACTIVE Organization UUID, or null when unlinked.",
        ),
    ]
    organization_name: Annotated[
        NonBlankSituationBoardText | None,
        Field(
            alias="organizationName",
            description="Linked ACTIVE Organization display name, or null when unlinked.",
        ),
    ]
    generated_at_ms: Annotated[
        TimestampMs,
        Field(alias="generatedAtMs", description="Snapshot generation time in Unix milliseconds."),
    ]
    counts: Annotated[
        SituationBoardBucketCountsSchema,
        Field(description="Exact bucket count histogram across merged items[]."),
    ]
    items: Annotated[
        list[GatewaySituationBoardItemSchema],
        Field(description="Canonically ordered merged Situation Board items."),
    ]
    upcoming: Annotated[
        list[GatewaySituationBoardUpcomingItemSchema],
        Field(
            max_length=int(SituationBoardBudgetEnum.MAX_UPCOMING_ITEMS),
            description="Bounded merged upcoming events ordered by (dueAtMs ASC, eventId ASC).",
        ),
    ]

    @model_validator(mode="after")
    def validate_project_board(self) -> Self:
        """Enforce all G7 single-response invariants from wire-project-first-p3.md §5.

        Args:
            None.
        Return:
            Validated ProjectSituationBoardResponse.
        """
        _validate_board_invariants(
            organization_id=self.organization_id,
            organization_name=self.organization_name,
            counts=self.counts,
            items=self.items,
            upcoming=self.upcoming,
        )
        result = self
        return result
