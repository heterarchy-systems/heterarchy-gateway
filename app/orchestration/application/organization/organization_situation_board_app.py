"""Source-preserving application for B7 workspace Situation Board and G7 schedule merge."""

from dataclasses import dataclass
from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue, ValidationError
from sqlalchemy import select

from app.console.application.hub.console_project_organization_app import (
    resolve_project_workspace_uuid,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import (
    ConsoleProjectORM,
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_situation_board_inner_dto import (
    BackendSituationBoardItemDto,
    BackendSituationBoardUpcomingItemDto,
    GatewaySituationBoardItemDto,
    GatewaySituationBoardUpcomingItemDto,
    SituationBoardBucketCountsDto,
    SituationBoardDrillDownDto,
    WorkspaceSituationBoardResponseDto,
)
from app.orchestration.application.inner_dto.types.orchestration_outcome_types import (
    OrchestrationBackendErrorDict,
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
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.schema.organization.orchestration_situation_board_schema import (
    BackendSituationBoardItemSchema,
    BackendSituationBoardUpcomingItemSchema,
    ProjectSituationBoardResponse,
    SituationBoardDrillDownSchema,
    WorkspaceSituationBoardResponse,
    situation_board_item_sort_key,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleOccurrenceStatusEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.situation_board_enums import (
    BackendSituationBoardItemKindEnum,
    BackendSituationBoardUpcomingKindEnum,
    GatewaySituationBoardItemKindEnum,
    GatewaySituationBoardUpcomingKindEnum,
    SituationBoardBucketEnum,
    SituationBoardBudgetEnum,
    SituationBoardDrillDownTargetEnum,
    SituationBoardWaitReasonEnum,
)

_WORKSPACES_PATH = "/internal/v1/workspaces"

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
    schedule_id: str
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
class _ProjectBoardSnapshot:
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
    """Return trimmed non-empty text or None when blank or absent.

    Args:
        raw: Optional raw string value.
    Return:
        Trimmed non-blank string or None.
    """
    if raw is None:
        return None
    cleaned = raw.strip()
    return cleaned if cleaned else None


def _parse_optional_non_nil_uuid(*, raw: str | None) -> UUID | None:
    """Parse an optional non-nil UUID string, returning None when invalid or blank.

    Args:
        raw: Optional raw UUID string from schedule storage.
    Return:
        Parsed non-nil UUID or None.
    """
    cleaned = _non_blank_or_none(raw=raw)
    if cleaned is None:
        return None
    try:
        parsed = UUID(cleaned)
    except ValueError:
        return None
    if parsed.int == 0:
        return None
    return parsed


def _resolve_team_pair(
    *,
    raw_team_id: str | None,
    raw_team_name: str | None,
) -> tuple[UUID | None, str | None]:
    """Resolve a schedule's team attribution only when both UUID and non-blank name exist.

    Args:
        raw_team_id: Persisted ScheduleORM.team_id string.
        raw_team_name: Persisted ScheduleORM.team_name string.
    Return:
        Paired (UUID, str) when both are valid, else (None, None).
    """
    team_uuid = _parse_optional_non_nil_uuid(raw=raw_team_id)
    team_name = _non_blank_or_none(raw=raw_team_name)
    if team_uuid is not None and team_name is not None:
        return (team_uuid, team_name)
    return (None, None)


def _to_drill_down_dto(*, drill_down: SituationBoardDrillDownSchema) -> SituationBoardDrillDownDto:
    """Convert one validated drill-down schema into its immutable DTO.

    Args:
        drill_down: Strictly validated drill-down target schema.
    Return:
        Immutable SituationBoardDrillDownDto.
    """
    result = SituationBoardDrillDownDto(
        target=SituationBoardDrillDownTargetEnum(drill_down.target),
        dag_run_id=drill_down.dag_run_id,
        organization_id=drill_down.organization_id,
        team_id=drill_down.team_id,
        decision_id=drill_down.decision_id,
        mission_id=drill_down.mission_id,
        discussion_session_id=drill_down.discussion_session_id,
        schedule_id=drill_down.schedule_id,
    )
    return result


def _to_backend_item_dto(*, item: BackendSituationBoardItemSchema) -> BackendSituationBoardItemDto:
    """Convert one validated B7 item schema into its immutable DTO.

    Args:
        item: Strictly validated backend Situation Board item schema.
    Return:
        Immutable BackendSituationBoardItemDto.
    """
    result = BackendSituationBoardItemDto(
        item_id=item.item_id,
        kind=BackendSituationBoardItemKindEnum(item.kind),
        bucket=SituationBoardBucketEnum(item.bucket),
        wait_reason=SituationBoardWaitReasonEnum(item.wait_reason),
        title=item.title,
        state_label=item.state_label,
        status_detail=item.status_detail,
        team_id=item.team_id,
        team_name=item.team_name,
        organization_id=item.organization_id,
        subject_id=item.subject_id,
        artifact_hint=item.artifact_hint,
        started_at_ms=item.started_at_ms,
        waiting_owner_since_ms=item.waiting_owner_since_ms,
        last_activity_at_ms=item.last_activity_at_ms,
        next_deadline_at_ms=item.next_deadline_at_ms,
        drill_down=_to_drill_down_dto(drill_down=item.drill_down),
    )
    return result


def _to_backend_upcoming_dto(
    *,
    event: BackendSituationBoardUpcomingItemSchema,
) -> BackendSituationBoardUpcomingItemDto:
    """Convert one validated B7 upcoming item schema into its immutable DTO.

    Args:
        event: Strictly validated backend upcoming deadline schema.
    Return:
        Immutable BackendSituationBoardUpcomingItemDto.
    """
    result = BackendSituationBoardUpcomingItemDto(
        event_id=event.event_id,
        kind=BackendSituationBoardUpcomingKindEnum(event.kind),
        title=event.title,
        due_at_ms=event.due_at_ms,
        team_id=event.team_id,
        team_name=event.team_name,
        item_id=event.item_id,
    )
    return result


def _parse_workspace_situation_board(
    payload: JsonValue,
    *,
    workspace_id: UUID,
) -> WorkspaceSituationBoardResponseDict:
    """Validate and convert a raw B7 JSON response payload into typed wire dicts.

    Args:
        payload: Raw decoded JSON value from Orchestration B7.
        workspace_id: Expected canonical workspace UUID requested by Gateway.
    Return:
        Validated B7 workspace Situation Board dictionary.
    """
    schema = WorkspaceSituationBoardResponse.model_validate(payload)
    if schema.workspace_id != workspace_id:
        raise ValueError("Workspace situation board read answered a different workspace")
    counts = SituationBoardBucketCountsDto(
        needs_owner=schema.counts.needs_owner,
        ready_for_review=schema.counts.ready_for_review,
        in_progress=schema.counts.in_progress,
        blocked=schema.counts.blocked,
        completed=schema.counts.completed,
    )
    result = WorkspaceSituationBoardResponseDto(
        workspace_id=schema.workspace_id,
        organization_id=schema.organization_id,
        organization_name=schema.organization_name,
        generated_at_ms=schema.generated_at_ms,
        counts=counts,
        items=tuple(_to_backend_item_dto(item=item) for item in schema.items),
        upcoming=tuple(_to_backend_upcoming_dto(event=event) for event in schema.upcoming),
    ).to_dict()
    return result


async def _load_project_board_snapshot(
    *,
    database: ConsoleDatabase,
    project_id: str,
) -> _ProjectBoardSnapshot | None:
    """Load the project, resolved workspace UUID, and matching schedules in one short DB session.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        project_id: Exact Console project identifier.
    Return:
        Immutable project board snapshot, or None when the project does not exist.
    """
    await database.ensure_schema()
    session = database.create_session()
    try:
        project_row = await session.get(ConsoleProjectORM, project_id)
        if project_row is None:
            return None
        workspace_uuid = resolve_project_workspace_uuid(row=project_row)
        schedule_keys = {str(workspace_uuid), project_row.project_id}
        schedule_rows = list(
            await session.scalars(
                select(ScheduleORM)
                .where(ScheduleORM.workspace_id.in_(schedule_keys))
                .order_by(ScheduleORM.created_at_ms.asc(), ScheduleORM.schedule_id.asc())
            )
        )
        occurrences_by_schedule: dict[str, list[_OccurrenceSnapshot]] = {}
        schedule_ids = tuple(row.schedule_id for row in schedule_rows)
        if schedule_ids:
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
            occurrence_rows = list(
                await session.scalars(
                    select(ScheduledOccurrenceORM)
                    .join(
                        latest_occurrence_ids,
                        latest_occurrence_ids.c.schedule_id == ScheduledOccurrenceORM.schedule_id,
                    )
                    .where(
                        (
                            ScheduledOccurrenceORM.occurrence_id
                            == latest_occurrence_ids.c.occurrence_id
                        )
                        | ScheduledOccurrenceORM.status.in_(_ACTIVE_OR_UNKNOWN_OCCURRENCE_STATUSES)
                    )
                    .order_by(
                        ScheduledOccurrenceORM.schedule_id.asc(),
                        ScheduledOccurrenceORM.created_at_ms.desc(),
                        ScheduledOccurrenceORM.updated_at_ms.desc(),
                        ScheduledOccurrenceORM.occurrence_id.asc(),
                    )
                )
            )
            for occ_row in occurrence_rows:
                occurrences_by_schedule.setdefault(occ_row.schedule_id, []).append(
                    _OccurrenceSnapshot(
                        occurrence_id=occ_row.occurrence_id,
                        schedule_id=occ_row.schedule_id,
                        status=occ_row.status,
                        created_at_ms=occ_row.created_at_ms,
                        updated_at_ms=occ_row.updated_at_ms,
                        execution_id=occ_row.execution_id,
                        error=occ_row.error,
                        result_summary=occ_row.result_summary,
                    )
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
        snapshot = _ProjectBoardSnapshot(
            project_id=project_row.project_id,
            project_name=project_name,
            workspace_uuid=workspace_uuid,
            schedules=schedules,
        )
    finally:
        await session.close()
    return snapshot


def _classify_schedule_state(*, schedule: _ScheduleSnapshot) -> _ClassifiedScheduleState | None:
    """Apply project-first-p3.md §2.2.F classification rules to one schedule snapshot.

    Args:
        schedule: Immutable schedule snapshot with newest-first occurrences.
    Return:
        Classified schedule state, or None when an idle schedule should be omitted from items[].
    """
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
    """Project one Console schedule into an optional board item and optional next-run event.

    Args:
        schedule: Immutable schedule snapshot.
    Return:
        Tuple of (optional GatewaySituationBoardItemDto, optional upcoming next-run DTO).
    """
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
        drill_down = SituationBoardDrillDownDto(
            target=SituationBoardDrillDownTargetEnum.SCHEDULE,
            dag_run_id=None,
            organization_id=org_uuid,
            team_id=team_uuid,
            decision_id=None,
            mission_id=None,
            discussion_session_id=None,
            schedule_id=schedule.schedule_id,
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
    """Copy a validated B7 item wire dict into the closed G7 item wire dict type.

    Args:
        item: Validated B7 item dictionary.
    Return:
        Complete G7 item dictionary preserving all backend fields verbatim.
    """
    result = GatewaySituationBoardItemDict(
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
    return result


def _promote_backend_upcoming(
    *,
    event: BackendSituationBoardUpcomingItemDict,
) -> GatewaySituationBoardUpcomingItemDict:
    """Copy a validated B7 upcoming wire dict into the closed G7 upcoming wire dict type.

    Args:
        event: Validated B7 upcoming deadline dictionary.
    Return:
        Complete G7 upcoming event dictionary preserving all backend fields verbatim.
    """
    result = GatewaySituationBoardUpcomingItemDict(
        eventId=event["eventId"],
        kind=event["kind"],
        title=event["title"],
        dueAtMs=event["dueAtMs"],
        teamId=event["teamId"],
        teamName=event["teamName"],
        itemId=event["itemId"],
    )
    return result


def _recompute_bucket_counts(
    *,
    items: list[GatewaySituationBoardItemDict],
) -> SituationBoardBucketCountsDict:
    """Compute the authoritative bucket histogram over the merged item list.

    Args:
        items: Merged Gateway Situation Board items.
    Return:
        Exact bucket counts dictionary.
    """
    counts: dict[SituationBoardBucketEnum, int] = {
        SituationBoardBucketEnum.NEEDS_OWNER: 0,
        SituationBoardBucketEnum.READY_FOR_REVIEW: 0,
        SituationBoardBucketEnum.IN_PROGRESS: 0,
        SituationBoardBucketEnum.BLOCKED: 0,
        SituationBoardBucketEnum.COMPLETED: 0,
    }
    for item in items:
        counts[SituationBoardBucketEnum(item["bucket"])] += 1
    result = SituationBoardBucketCountsDto(
        needs_owner=counts[SituationBoardBucketEnum.NEEDS_OWNER],
        ready_for_review=counts[SituationBoardBucketEnum.READY_FOR_REVIEW],
        in_progress=counts[SituationBoardBucketEnum.IN_PROGRESS],
        blocked=counts[SituationBoardBucketEnum.BLOCKED],
        completed=counts[SituationBoardBucketEnum.COMPLETED],
    ).to_dict()
    return result


def _merge_project_situation_board(
    *,
    snapshot: _ProjectBoardSnapshot,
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

    result = ProjectSituationBoardResponseDict(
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
    return result


class OrganizationSituationBoardApplication:
    """Forward the B7 workspace Situation Board read to Orchestration."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            calling: Request-scoped caller carrying upstream authorization.
        Return:
            None.
        """
        self._calling = calling

    async def fetch_workspace_situation_board(
        self,
        *,
        workspace_id: UUID,
    ) -> OrchestrationOutcomeDto[WorkspaceSituationBoardResponseDict]:
        """Read the workspace Situation Board snapshot from Orchestration B7 once.

        Args:
            workspace_id: Canonical Orchestration workspace UUID.
        Return:
            Original source HTTP status and typed B7 board response or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{_WORKSPACES_PATH}/{workspace_id}/situation-board",
            parse_result=partial(_parse_workspace_situation_board, workspace_id=workspace_id),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result


async def read_project_situation_board(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    project_id: str,
) -> OrchestrationOutcomeDto[ProjectSituationBoardResponseDict]:
    """Read the G7 project Situation Board merging Orchestration B7 and Console schedules.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Request-scoped Orchestration caller.
        project_id: Exact Console project identifier.
    Return:
        404 PROJECT_NOT_FOUND, upstream error passthrough, or validated 200 G7 response.
    """
    snapshot = await _load_project_board_snapshot(database=database, project_id=project_id)
    if snapshot is None:
        missing = OrchestrationOutcomeDto[ProjectSituationBoardResponseDict](
            status_code=status.HTTP_404_NOT_FOUND,
            body_kind=UpstreamReplyKind.ERROR,
            response=OrchestrationBackendErrorDict(
                code="PROJECT_NOT_FOUND",
                message=f"Console project '{project_id}' was not found",
                retryable=False,
            ),
        )
        return missing

    outcome = await OrganizationSituationBoardApplication(
        calling=orchestration_calling
    ).fetch_workspace_situation_board(workspace_id=snapshot.workspace_uuid)
    read = outcome.response
    if "workspaceId" not in read:
        error_result = OrchestrationOutcomeDto[ProjectSituationBoardResponseDict](
            status_code=outcome.status_code,
            body_kind=outcome.body_kind,
            response=read,
        )
        return error_result

    merged = _merge_project_situation_board(snapshot=snapshot, workspace_board=read)
    try:
        ProjectSituationBoardResponse.model_validate(merged)
    except (ValidationError, ValueError) as error:
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="orchestration_invalid_payload",
            message="Merged project situation board failed contract validation",
            retryable=False,
            workspace_id=snapshot.workspace_uuid,
        ) from error

    result = OrchestrationOutcomeDto[ProjectSituationBoardResponseDict](
        status_code=outcome.status_code,
        body_kind=outcome.body_kind,
        response=merged,
    )
    return result
