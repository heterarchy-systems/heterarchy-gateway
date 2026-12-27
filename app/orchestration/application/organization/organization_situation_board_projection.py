"""Console schedule snapshot loading, P3 state classification, and G7 Situation Board merge."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.console.application.hub.console_project_organization_app import (
    resolve_project_workspace_uuid,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import (
    ConsoleProjectORM,
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.utils.result_summary_utils import cut_with_mark
from app.orchestration.application.inner_dto.organization.organization_situation_board_inner_dto import (
    GatewaySituationBoardItemDto,
    GatewaySituationBoardUpcomingItemDto,
    ScheduleDrillDownDto,
    SituationBoardBucketCountsDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_situation_board_types import (
    BackendSituationBoardItemDict,
    BackendSituationBoardUpcomingItemDict,
    GatewaySituationBoardItemDict,
    GatewaySituationBoardUpcomingItemDict,
    ProjectSituationBoardResponseDict,
    SituationBoardBucketCountsDict,
    WorkspaceSituationBoardResponseDict,
)
from app.orchestration.schema.organization.orchestration_situation_board_schema import (
    situation_board_item_sort_key,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleBudgetEnum,
    ScheduleOccurrenceStatusEnum,
)
from app.shared.ingredient_element.orchestration.situation_board_enums import (
    GatewaySituationBoardItemKindEnum,
    GatewaySituationBoardUpcomingKindEnum,
    SituationBoardBucketEnum,
    SituationBoardBudgetEnum,
    SituationBoardWaitReasonEnum,
)

_ACTIVE_OCCURRENCE_STATUSES: tuple[str, ...] = (
    ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value,
    ScheduleOccurrenceStatusEnum.DISPATCHING.value,
    ScheduleOccurrenceStatusEnum.RUN_CREATED.value,
    ScheduleOccurrenceStatusEnum.RUNNING.value,
)
_ACTIVE_OR_UNKNOWN_OCCURRENCE_STATUSES: tuple[str, ...] = (
    ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
    *_ACTIVE_OCCURRENCE_STATUSES,
)
_TERMINAL_OCCURRENCE_STATUSES: tuple[str, ...] = (
    ScheduleOccurrenceStatusEnum.COMPLETED.value,
    ScheduleOccurrenceStatusEnum.FAILED.value,
    ScheduleOccurrenceStatusEnum.SKIPPED.value,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _OccurrenceSnapshot:
    """Immutable snapshot of one persisted ScheduledOccurrenceORM row."""

    occurrence_id: str
    status: str
    created_at_ms: int
    updated_at_ms: int
    execution_id: str | None
    error: str | None
    result_summary: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _ScheduleSnapshot:
    """Immutable snapshot of one persisted ScheduleORM row and its relevant occurrences."""

    schedule_id: str
    title: str
    enabled: bool
    created_at_ms: int
    updated_at_ms: int
    team_id: str | None
    team_name: str | None
    organization_id: str | None
    approval_state: str
    escalation_reason: str | None
    next_run_at_ms: int | None
    occurrences: tuple[_OccurrenceSnapshot, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectBoardSnapshot:
    """Immutable Console DB snapshot of a project, resolved workspace, and schedules."""

    project_id: str
    project_name: str
    workspace_uuid: UUID
    schedules: tuple[_ScheduleSnapshot, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class _ClassifiedScheduleState:
    """Intermediate classification state for one schedule row."""

    bucket: SituationBoardBucketEnum
    wait_reason: SituationBoardWaitReasonEnum
    waiting_owner_since_ms: int | None
    state_label: str
    status_detail: str | None
    occurrence: _OccurrenceSnapshot | None


def _non_blank_or_none(*, raw: str | None) -> str | None:
    """Return trimmed non-empty text or None when blank or absent."""
    if raw is None:
        return None
    cleaned = raw.strip()
    return cleaned if cleaned else None


def _parse_optional_non_nil_uuid(*, raw: str | None) -> UUID | None:
    """Parse an optional non-nil UUID string, returning None when invalid or blank."""
    cleaned = _non_blank_or_none(raw=raw)
    if cleaned is None:
        return None
    try:
        parsed = UUID(cleaned)
    except ValueError:
        return None
    return parsed if parsed.int != 0 else None


def _resolve_team_pair(
    *,
    raw_team_id: str | None,
    raw_team_name: str | None,
) -> tuple[UUID | None, str | None]:
    """Resolve schedule team attribution only when both UUID and non-blank name exist."""
    team_uuid = _parse_optional_non_nil_uuid(raw=raw_team_id)
    team_name = _non_blank_or_none(raw=raw_team_name)
    if team_uuid is not None and team_name is not None:
        return (team_uuid, team_name)
    return (None, None)


async def _load_occurrences_by_schedule(
    *, session: AsyncSession, schedule_ids: tuple[str, ...]
) -> dict[str, list[_OccurrenceSnapshot]]:
    """Load each schedule's latest occurrence and every active or unknown one, newest first."""
    occurrences_by_schedule: dict[str, list[_OccurrenceSnapshot]] = {}
    if not schedule_ids:
        return occurrences_by_schedule
    latest_occurrence_ids = (
        select(
            ScheduleORM.schedule_id.label("schedule_id"),
            select(ScheduledOccurrenceORM.occurrence_id)
            .where(ScheduledOccurrenceORM.schedule_id == ScheduleORM.schedule_id)
            .order_by(
                ScheduledOccurrenceORM.created_at_ms.desc(),
                ScheduledOccurrenceORM.updated_at_ms.desc(),
                ScheduledOccurrenceORM.occurrence_id.asc(),
            )
            .limit(1)
            .correlate(ScheduleORM)
            .scalar_subquery()
            .label("occurrence_id"),
        )
        .where(ScheduleORM.schedule_id.in_(schedule_ids))
        .subquery()
    )
    preview_max_chars = int(ScheduleBudgetEnum.RESULT_SUMMARY_PREVIEW_MAX_CHARS)
    # The stored summary holds up to 32 KiB of a run's final text; the board shows a preview.
    occurrence_rows = await session.execute(
        select(
            ScheduledOccurrenceORM.schedule_id,
            ScheduledOccurrenceORM.occurrence_id,
            ScheduledOccurrenceORM.status,
            ScheduledOccurrenceORM.created_at_ms,
            ScheduledOccurrenceORM.updated_at_ms,
            ScheduledOccurrenceORM.execution_id,
            ScheduledOccurrenceORM.error,
            func.left(
                ScheduledOccurrenceORM.result_summary,
                preview_max_chars,
            ),
            func.length(ScheduledOccurrenceORM.result_summary),
        )
        .join(
            latest_occurrence_ids,
            latest_occurrence_ids.c.schedule_id == ScheduledOccurrenceORM.schedule_id,
        )
        .where(
            (ScheduledOccurrenceORM.occurrence_id == latest_occurrence_ids.c.occurrence_id)
            | ScheduledOccurrenceORM.status.in_(_ACTIVE_OR_UNKNOWN_OCCURRENCE_STATUSES)
        )
        .order_by(
            ScheduledOccurrenceORM.schedule_id.asc(),
            ScheduledOccurrenceORM.created_at_ms.desc(),
            ScheduledOccurrenceORM.updated_at_ms.desc(),
            ScheduledOccurrenceORM.occurrence_id.asc(),
        )
    )
    for (
        schedule_id,
        occurrence_id,
        status,
        created_at_ms,
        updated_at_ms,
        execution_id,
        error,
        summary_start,
        summary_chars,
    ) in occurrence_rows:
        occurrences_by_schedule.setdefault(schedule_id, []).append(
            _OccurrenceSnapshot(
                occurrence_id=occurrence_id,
                status=status,
                created_at_ms=created_at_ms,
                updated_at_ms=updated_at_ms,
                execution_id=execution_id,
                error=error,
                result_summary=(
                    cut_with_mark(
                        text=summary_start,
                        total_chars=summary_chars,
                        max_chars=preview_max_chars,
                    )
                    if summary_start is not None
                    else None
                ),
            )
        )
    return occurrences_by_schedule


async def load_project_board_snapshot(
    *,
    database: ConsoleDatabase,
    project_id: str,
) -> ProjectBoardSnapshot | None:
    """Load the project, resolved workspace UUID, and matching schedules in one short DB session.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        project_id: Exact Console project identifier.
    Return:
        Immutable ProjectBoardSnapshot, or None when the project does not exist.
    """
    await database.ensure_schema()
    async with database.create_session() as session:
        project_row = await session.get(ConsoleProjectORM, project_id)
        if project_row is None:
            return None
        workspace_uuid = resolve_project_workspace_uuid(row=project_row)
        schedule_keys = {str(workspace_uuid), project_row.project_id}
        schedule_rows = list(
            await session.scalars(
                select(ScheduleORM)
                .options(
                    load_only(
                        ScheduleORM.title,
                        ScheduleORM.enabled,
                        ScheduleORM.created_at_ms,
                        ScheduleORM.updated_at_ms,
                        ScheduleORM.team_id,
                        ScheduleORM.team_name,
                        ScheduleORM.organization_id,
                        ScheduleORM.approval_state,
                        ScheduleORM.escalation_reason,
                        ScheduleORM.next_run_at_ms,
                        raiseload=True,
                    )
                )
                .where(ScheduleORM.workspace_id.in_(schedule_keys))
                .order_by(ScheduleORM.created_at_ms.asc(), ScheduleORM.schedule_id.asc())
            )
        )
        occurrences_by_schedule = await _load_occurrences_by_schedule(
            session=session, schedule_ids=tuple(row.schedule_id for row in schedule_rows)
        )
        schedules = tuple(
            _ScheduleSnapshot(
                schedule_id=row.schedule_id,
                title=row.title,
                enabled=row.enabled,
                created_at_ms=row.created_at_ms,
                updated_at_ms=row.updated_at_ms,
                team_id=row.team_id,
                team_name=row.team_name,
                organization_id=row.organization_id,
                approval_state=row.approval_state,
                escalation_reason=row.escalation_reason,
                next_run_at_ms=row.next_run_at_ms,
                occurrences=tuple(occurrences_by_schedule.get(row.schedule_id, ())),
            )
            for row in schedule_rows
        )
        project_name = _non_blank_or_none(raw=project_row.display_name) or project_row.project_id
        snapshot = ProjectBoardSnapshot(
            project_id=project_row.project_id,
            project_name=project_name,
            workspace_uuid=workspace_uuid,
            schedules=schedules,
        )
    return snapshot


def _classify_schedule_state(*, schedule: _ScheduleSnapshot) -> _ClassifiedScheduleState | None:
    """Apply P3 schedule classification rules to one schedule snapshot."""
    if schedule.approval_state == ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL.value:
        return _ClassifiedScheduleState(
            bucket=SituationBoardBucketEnum.NEEDS_OWNER,
            wait_reason=SituationBoardWaitReasonEnum.OWNER_DECISION,
            waiting_owner_since_ms=max(0, schedule.updated_at_ms),
            state_label="PENDING_CEO_APPROVAL",
            status_detail=_non_blank_or_none(raw=schedule.escalation_reason),
            occurrence=None,
        )

    unknown_occurrences = [
        occ
        for occ in schedule.occurrences
        if occ.status == ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value
    ]
    if unknown_occurrences:
        latest_unknown = max(
            unknown_occurrences,
            key=lambda occ: (occ.updated_at_ms, occ.created_at_ms, occ.occurrence_id),
        )
        return _ClassifiedScheduleState(
            bucket=SituationBoardBucketEnum.NEEDS_OWNER,
            wait_reason=SituationBoardWaitReasonEnum.DISPATCH_UNKNOWN,
            waiting_owner_since_ms=max(0, latest_unknown.updated_at_ms),
            state_label="DISPATCH_UNKNOWN",
            status_detail=_non_blank_or_none(raw=latest_unknown.error),
            occurrence=latest_unknown,
        )

    active_occurrences = [
        occ for occ in schedule.occurrences if occ.status in _ACTIVE_OCCURRENCE_STATUSES
    ]
    if active_occurrences:
        active = active_occurrences[0]
        wait_reason = (
            SituationBoardWaitReasonEnum.WAITING_EXECUTOR
            if active.status == ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value
            else SituationBoardWaitReasonEnum.NONE
        )
        return _ClassifiedScheduleState(
            bucket=SituationBoardBucketEnum.IN_PROGRESS,
            wait_reason=wait_reason,
            waiting_owner_since_ms=None,
            state_label=active.status.upper(),
            status_detail=(
                _non_blank_or_none(raw=active.result_summary)
                or _non_blank_or_none(raw=active.error)
            ),
            occurrence=active,
        )

    latest = schedule.occurrences[0] if schedule.occurrences else None
    if latest is not None and latest.status == ScheduleOccurrenceStatusEnum.BLOCKED.value:
        return _ClassifiedScheduleState(
            bucket=SituationBoardBucketEnum.BLOCKED,
            wait_reason=SituationBoardWaitReasonEnum.SCHEDULE_BLOCKED,
            waiting_owner_since_ms=None,
            state_label="BLOCKED",
            status_detail=_non_blank_or_none(raw=latest.error),
            occurrence=latest,
        )

    if (
        latest is not None and latest.status in _TERMINAL_OCCURRENCE_STATUSES
    ) or schedule.approval_state == ScheduleApprovalStateEnum.REJECTED.value:
        terminal_occ = (
            latest
            if latest is not None and latest.status in _TERMINAL_OCCURRENCE_STATUSES
            else None
        )
        status_detail = (
            _non_blank_or_none(raw=terminal_occ.error)
            or _non_blank_or_none(raw=terminal_occ.result_summary)
            if terminal_occ is not None
            else _non_blank_or_none(raw=schedule.escalation_reason)
        )
        return _ClassifiedScheduleState(
            bucket=SituationBoardBucketEnum.COMPLETED,
            wait_reason=SituationBoardWaitReasonEnum.NONE,
            waiting_owner_since_ms=None,
            state_label=terminal_occ.status.upper() if terminal_occ is not None else "REJECTED",
            status_detail=status_detail,
            occurrence=terminal_occ,
        )

    return None


def _project_schedule(
    *,
    schedule: _ScheduleSnapshot,
) -> tuple[GatewaySituationBoardItemDto | None, GatewaySituationBoardUpcomingItemDto | None]:
    """Project one Console schedule into an optional board item and optional next-run event."""
    title = _non_blank_or_none(raw=schedule.title) or schedule.schedule_id
    item_id = f"schedule:{schedule.schedule_id}"
    org_uuid = _parse_optional_non_nil_uuid(raw=schedule.organization_id)
    team_uuid, team_name = _resolve_team_pair(
        raw_team_id=schedule.team_id,
        raw_team_name=schedule.team_name,
    )
    enabled_approved = (
        schedule.enabled and schedule.approval_state == ScheduleApprovalStateEnum.APPROVED.value
    )
    next_deadline_at_ms = (
        schedule.next_run_at_ms
        if enabled_approved and schedule.next_run_at_ms is not None and schedule.next_run_at_ms >= 0
        else None
    )

    classified = _classify_schedule_state(schedule=schedule)
    board_item: GatewaySituationBoardItemDto | None = None
    if classified is not None:
        occ = classified.occurrence
        started_at_ms = max(0, occ.created_at_ms if occ is not None else schedule.created_at_ms)
        occ_updated_ms = occ.updated_at_ms if occ is not None else schedule.updated_at_ms
        last_activity_at_ms = max(started_at_ms, occ_updated_ms, schedule.updated_at_ms)
        artifact_hint = _non_blank_or_none(raw=occ.execution_id) if occ is not None else None
        drill_down = ScheduleDrillDownDto(
            schedule_id=schedule.schedule_id,
            organization_id=org_uuid,
            team_id=team_uuid,
        )
        board_item = GatewaySituationBoardItemDto(
            item_id=item_id,
            kind=GatewaySituationBoardItemKindEnum.SCHEDULE,
            bucket=classified.bucket,
            wait_reason=classified.wait_reason,
            title=title,
            state_label=classified.state_label,
            status_detail=classified.status_detail,
            team_id=team_uuid,
            team_name=team_name,
            organization_id=org_uuid,
            subject_id=schedule.schedule_id,
            artifact_hint=artifact_hint,
            started_at_ms=started_at_ms,
            waiting_owner_since_ms=classified.waiting_owner_since_ms,
            last_activity_at_ms=last_activity_at_ms,
            next_deadline_at_ms=next_deadline_at_ms,
            drill_down=drill_down,
        )

    upcoming_item: GatewaySituationBoardUpcomingItemDto | None = None
    if next_deadline_at_ms is not None:
        upcoming_item = GatewaySituationBoardUpcomingItemDto(
            event_id=f"schedule:{schedule.schedule_id}:NEXT",
            kind=GatewaySituationBoardUpcomingKindEnum.SCHEDULE_NEXT_RUN,
            title=title,
            due_at_ms=next_deadline_at_ms,
            team_id=team_uuid,
            team_name=team_name,
            item_id=item_id if board_item is not None else None,
        )
    return (board_item, upcoming_item)


def _promote_backend_item(*, item: BackendSituationBoardItemDict) -> GatewaySituationBoardItemDict:
    """Copy a validated B7 item wire dict into the closed G7 item wire dict type."""
    return GatewaySituationBoardItemDict(
        itemId=item["itemId"],
        kind=item["kind"],
        bucket=item["bucket"],
        waitReason=item["waitReason"],
        title=item["title"],
        stateLabel=item["stateLabel"],
        statusDetail=item["statusDetail"],
        teamId=item["teamId"],
        teamName=item["teamName"],
        organizationId=item["organizationId"],
        subjectId=item["subjectId"],
        artifactHint=item["artifactHint"],
        startedAtMs=item["startedAtMs"],
        waitingOwnerSinceMs=item["waitingOwnerSinceMs"],
        lastActivityAtMs=item["lastActivityAtMs"],
        nextDeadlineAtMs=item["nextDeadlineAtMs"],
        drillDown=item["drillDown"],
    )


def _promote_backend_upcoming(
    *,
    event: BackendSituationBoardUpcomingItemDict,
) -> GatewaySituationBoardUpcomingItemDict:
    """Copy a validated B7 upcoming wire dict into the closed G7 upcoming wire dict type."""
    return GatewaySituationBoardUpcomingItemDict(
        eventId=event["eventId"],
        kind=event["kind"],
        title=event["title"],
        dueAtMs=event["dueAtMs"],
        teamId=event["teamId"],
        teamName=event["teamName"],
        itemId=event["itemId"],
    )


def _recompute_bucket_counts(
    *,
    items: list[GatewaySituationBoardItemDict],
) -> SituationBoardBucketCountsDict:
    """Compute the authoritative bucket histogram over the merged item list."""
    counts: dict[SituationBoardBucketEnum, int] = {
        SituationBoardBucketEnum.NEEDS_OWNER: 0,
        SituationBoardBucketEnum.READY_FOR_REVIEW: 0,
        SituationBoardBucketEnum.IN_PROGRESS: 0,
        SituationBoardBucketEnum.BLOCKED: 0,
        SituationBoardBucketEnum.COMPLETED: 0,
    }
    for item in items:
        counts[SituationBoardBucketEnum(item["bucket"])] += 1
    return SituationBoardBucketCountsDto(
        needs_owner=counts[SituationBoardBucketEnum.NEEDS_OWNER],
        ready_for_review=counts[SituationBoardBucketEnum.READY_FOR_REVIEW],
        in_progress=counts[SituationBoardBucketEnum.IN_PROGRESS],
        blocked=counts[SituationBoardBucketEnum.BLOCKED],
        completed=counts[SituationBoardBucketEnum.COMPLETED],
    ).to_dict()


def merge_project_situation_board(
    *,
    snapshot: ProjectBoardSnapshot,
    workspace_board: WorkspaceSituationBoardResponseDict,
) -> ProjectSituationBoardResponseDict:
    """Merge validated B7 workspace board items and deadlines with Console schedules.

    Args:
        snapshot: Loaded project and schedule snapshot.
        workspace_board: Validated B7 workspace Situation Board response dictionary.
    Return:
        Canonically sorted, recounted G7 project Situation Board response dictionary.
    """
    merged_items: list[GatewaySituationBoardItemDict] = [
        _promote_backend_item(item=item) for item in workspace_board["items"]
    ]
    merged_upcoming: list[GatewaySituationBoardUpcomingItemDict] = [
        _promote_backend_upcoming(event=event) for event in workspace_board["upcoming"]
    ]
    for schedule in snapshot.schedules:
        schedule_item, schedule_upcoming = _project_schedule(schedule=schedule)
        if schedule_item is not None:
            merged_items.append(schedule_item.to_dict())
        if schedule_upcoming is not None:
            merged_upcoming.append(schedule_upcoming.to_dict())

    merged_items.sort(
        key=lambda item: situation_board_item_sort_key(
            bucket=SituationBoardBucketEnum(item["bucket"]),
            waiting_owner_since_ms=item["waitingOwnerSinceMs"],
            started_at_ms=item["startedAtMs"],
            last_activity_at_ms=item["lastActivityAtMs"],
            item_id=item["itemId"],
        )
    )
    merged_upcoming.sort(key=lambda event: (event["dueAtMs"], event["eventId"]))
    capped_upcoming = merged_upcoming[: int(SituationBoardBudgetEnum.MAX_UPCOMING_ITEMS)]
    counts = _recompute_bucket_counts(items=merged_items)

    return ProjectSituationBoardResponseDict(
        projectId=snapshot.project_id,
        projectName=snapshot.project_name,
        workspaceId=workspace_board["workspaceId"],
        organizationId=workspace_board["organizationId"],
        organizationName=workspace_board["organizationName"],
        generatedAtMs=workspace_board["generatedAtMs"],
        counts=counts,
        items=merged_items,
        upcoming=capped_upcoming,
    )
