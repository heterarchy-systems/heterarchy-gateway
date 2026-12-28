"""Organization/Team emergency stop controls and cascade team deletion orchestration."""

from itertools import batched
from uuid import UUID

from fastapi import status
from sqlalchemy import ColumnElement, and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.database.console_hub_orm import (
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.database.console_item_cleanup_db import (
    hard_delete_console_dag_run_rows,
    hard_delete_console_discussion_rows,
)
from app.console.exceptions.console_exceptions import console_not_found_error
from app.console.schema.hub.console_org_control_schema import (
    StopOrganizationResponse,
    StopOrganizationTeamResponse,
)
from app.console.utils.discussion_upstream_utils import forward_orchestration_json
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.dag_run.dag_run_event_app import DagRunConvergenceApplication
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationTeamMutationResponseDict,
)
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_event_schema import AbortDagRunRequest
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    DagRunInspectionResponse,
    DagRunListResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import DagRunSchema
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationTeamDeleteRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationLedgerResponse,
)
from app.orchestration.schema.organization.orchestration_situation_board_schema import (
    WorkspaceSituationBoardResponse,
)
from app.orchestration.utils.orchestration_route_utils import raise_on_orchestration_rejection
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.filter_module.orchestration_filter import (
    MAX_DAG_RUN_LIST_SIZE,
    DagRunListFilter,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleExecutionKindEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import DagRunStateEnum
from app.shared.ingredient_element.orchestration.situation_board_enums import (
    BackendSituationBoardItemKindEnum,
    SituationBoardBucketEnum,
)

# Each DAG expands to six bound metadata values. asyncpg accepts at most 32,767 per query.
_DELETE_BATCH_SIZE = 4_096
_OPEN_DAG_STATES: tuple[str, ...] = (
    DagRunStateEnum.ACTIVE.value,
    DagRunStateEnum.CONVERGING.value,
    DagRunStateEnum.REPLAN_REQUESTED.value,
    DagRunStateEnum.HUMAN_REVIEW.value,
)
# Stop spares a result nobody has reviewed; a delete removes it with the Team.
_DELETE_ABORT_DAG_STATES: tuple[str, ...] = (
    *_OPEN_DAG_STATES,
    DagRunStateEnum.CANDIDATE_READY.value,
)


async def _fetch_org_ledger(
    *,
    orchestration_calling: OrchestrationCalling,
    organization_id: UUID,
) -> OrganizationLedgerResponse:
    """Load the authoritative Native Organization ledger or raise upstream rejection.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
        organization_id: Target Native Organization UUID.
    Return:
        Validated OrganizationLedgerResponse.
    """
    outcome = await OrganizationNativeApplication(calling=orchestration_calling).fetch_ledger(
        organization_id=organization_id
    )
    raise_on_orchestration_rejection(outcome=outcome)
    return OrganizationLedgerResponse.model_validate(outcome.response)


def _require_organization_workspace_id(*, workspace_id: UUID | None) -> UUID:
    """Require a Workspace before organization controls mutate state.

    Args:
        workspace_id: Optional Workspace identity from the Native Organization ledger.
    Return:
        Workspace UUID required to read and control the organization's DAG runs.
    Raises:
        OrchestrationExcept: The ledger did not identify a Workspace.
    """
    if workspace_id is None:
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="orchestration_invalid_payload",
            message="Organization Workspace is required to confirm DAG-run state",
            retryable=False,
            workspace_id=None,
        )
    return workspace_id


async def _list_workspace_dag_runs(
    *,
    orchestration_calling: OrchestrationCalling,
    workspace_id: UUID,
) -> list[DagRunSchema]:
    """Load the authoritative workspace DAG-run list or raise its typed rejection.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
        workspace_id: Target workspace UUID.
    Return:
        List of validated DagRunSchema records.
    """
    outcome = await DagRunApplication(calling=orchestration_calling).fetch_dag_runs(
        workspace_id=workspace_id,
        filters=DagRunListFilter(limit=MAX_DAG_RUN_LIST_SIZE),
    )
    if outcome.body_kind is not UpstreamReplyKind.RESULT:
        raise_on_orchestration_rejection(outcome=outcome)
    return list(DagRunListResponse.model_validate(outcome.response).runs)


async def _list_team_dag_runs_for_delete(
    *,
    orchestration_calling: OrchestrationCalling,
    workspace_id: UUID,
    team_id: UUID,
) -> list[DagRunSchema]:
    """List the Team's recent runs and every older one that is still open.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
        workspace_id: Target workspace UUID.
        team_id: Organization Team UUID about to be deleted.
    Return:
        List of validated DagRunSchema records of the Team.
    """
    runs = await _list_workspace_dag_runs(
        orchestration_calling=orchestration_calling,
        workspace_id=workspace_id,
    )
    team_runs = [run for run in runs if run.team_id == team_id]
    if len(runs) < MAX_DAG_RUN_LIST_SIZE:
        return team_runs
    # The run list has no paging; the situation board holds every open run of the workspace.
    board = await forward_orchestration_json(
        calling=orchestration_calling,
        method="GET",
        path=f"/internal/v1/workspaces/{workspace_id}/situation-board",
        model=WorkspaceSituationBoardResponse,
        expected_statuses=(status.HTTP_200_OK,),
        body=None,
        params=None,
        normalizer=None,
    )
    listed_ids = {str(run.dag_run_id) for run in runs}
    dag_run_app = DagRunApplication(calling=orchestration_calling)
    for item in board.items:
        if (
            item.kind != BackendSituationBoardItemKindEnum.DAG_RUN
            or item.bucket == SituationBoardBucketEnum.COMPLETED
            or item.team_id != team_id
            or item.subject_id in listed_ids
        ):
            continue
        inspection = await dag_run_app.inspect_dag_run(
            workspace_id=workspace_id,
            dag_run_id=UUID(item.subject_id),
        )
        raise_on_orchestration_rejection(outcome=inspection)
        team_runs.append(DagRunInspectionResponse.model_validate(inspection.response).run)
    return team_runs


async def _abort_dag_runs(
    *,
    orchestration_calling: OrchestrationCalling,
    workspace_id: UUID,
    runs: list[DagRunSchema],
    abort_states: tuple[str, ...],
    session: AsyncSession,
) -> list[str]:
    """Abort open runs and list only those confirmed aborted by this request.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
        workspace_id: Target workspace UUID.
        runs: Matching DAG-run records to inspect and abort when open.
        abort_states: Run states to abort.
        session: Open Console session used to clear linked parked schedule occurrences.
    Return:
        Ordered list of newly confirmed aborted DAG-run UUID strings. Terminal 409 readbacks
        are omitted.
    """
    convergence_app = DagRunConvergenceApplication(orchestration_calling=orchestration_calling)
    dag_run_app = DagRunApplication(calling=orchestration_calling)
    aborted: list[str] = []
    for run in runs:
        if str(run.state) not in abort_states:
            continue
        outcome = await convergence_app.abort_in_session(
            workspace_id=workspace_id,
            dag_run_id=run.dag_run_id,
            request=AbortDagRunRequest(),
            session=session,
        )
        if outcome.status_code == status.HTTP_409_CONFLICT:
            readback = await dag_run_app.inspect_dag_run(
                workspace_id=workspace_id,
                dag_run_id=run.dag_run_id,
            )
            raise_on_orchestration_rejection(outcome=readback)
            current_run = DagRunInspectionResponse.model_validate(readback.response).run
            if str(current_run.state) in abort_states:
                if outcome.body_kind is UpstreamReplyKind.ERROR:
                    raise_on_orchestration_rejection(outcome=outcome)
                raise OrchestrationExcept(
                    status_code=status.HTTP_409_CONFLICT,
                    code="orchestration_invalid_payload",
                    message="DAG-run abort conflicted while the canonical run remains open",
                    retryable=False,
                    workspace_id=workspace_id,
                )
            continue

        if outcome.body_kind is not UpstreamReplyKind.RESULT:
            raise_on_orchestration_rejection(outcome=outcome)
        aborted_run = DagRunSchema.model_validate(outcome.response)
        if str(aborted_run.state) != DagRunStateEnum.ABORTED.value:
            raise OrchestrationExcept(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="orchestration_invalid_payload",
                message="Orchestration did not confirm the DAG run was aborted",
                retryable=False,
                workspace_id=workspace_id,
            )
        aborted.append(str(run.dag_run_id))
    return aborted


async def stop_organization_team(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    organization_id: UUID,
    team_id: UUID,
    pause_schedules: bool,
) -> StopOrganizationTeamResponse:
    """Abort all open DAG runs of one Organization Team and optionally pause its schedules.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        organization_id: Target Native Organization UUID.
        team_id: Target Organization Team UUID.
        pause_schedules: Whether to disable enabled schedules bound to ``team_id``.
    Return:
        StopOrganizationTeamResponse listing aborted DAG runs and paused schedules.
    """
    ledger = await _fetch_org_ledger(
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )
    workspace_id = _require_organization_workspace_id(workspace_id=ledger.organization.workspace_id)
    team_id_str = str(team_id)
    if not any(str(entry.team.team_id) == team_id_str for entry in ledger.teams):
        raise console_not_found_error(message=f"Organization team '{team_id_str}' was not found")
    runs = await _list_workspace_dag_runs(
        orchestration_calling=orchestration_calling,
        workspace_id=workspace_id,
    )
    team_runs = [run for run in runs if run.team_id is not None and str(run.team_id) == team_id_str]
    aborted_ids = await _abort_dag_runs(
        orchestration_calling=orchestration_calling,
        workspace_id=workspace_id,
        runs=team_runs,
        abort_states=_OPEN_DAG_STATES,
        session=session,
    )

    paused_schedule_ids: list[str] = []
    if pause_schedules:
        now_ms = now_epoch_ms()
        paused_schedule_ids = list(
            await session.scalars(
                update(ScheduleORM)
                .where(
                    ScheduleORM.team_id == team_id_str,
                    ScheduleORM.enabled.is_(True),
                )
                .values(
                    enabled=False,
                    next_run_at_ms=None,
                    updated_at_ms=now_ms,
                    admission_revision=ScheduleORM.admission_revision + 1,
                )
                .returning(ScheduleORM.schedule_id)
                .execution_options(synchronize_session=False)
            )
        )
        if paused_schedule_ids:
            await session.commit()

    return StopOrganizationTeamResponse(
        organization_id=str(organization_id),
        team_id=team_id_str,
        aborted_dag_run_ids=aborted_ids,
        paused_schedule_ids=paused_schedule_ids,
    )


async def stop_organization(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    organization_id: UUID,
    pause_schedules: bool,
) -> StopOrganizationResponse:
    """Abort all open DAG runs across an Organization and optionally pause all its schedules.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        organization_id: Target Native Organization UUID.
        pause_schedules: Whether to disable enabled schedules bound to the Organization or its teams.
    Return:
        StopOrganizationResponse listing aborted DAG runs and paused schedules.
    """
    ledger = await _fetch_org_ledger(
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )
    workspace_id = _require_organization_workspace_id(workspace_id=ledger.organization.workspace_id)
    org_id_str = str(organization_id)
    team_ids = {str(entry.team.team_id) for entry in ledger.teams}
    runs = await _list_workspace_dag_runs(
        orchestration_calling=orchestration_calling,
        workspace_id=workspace_id,
    )
    org_runs = [
        run
        for run in runs
        if (run.organization_id is not None and str(run.organization_id) == org_id_str)
        or (run.team_id is not None and str(run.team_id) in team_ids)
    ]
    aborted_ids = await _abort_dag_runs(
        orchestration_calling=orchestration_calling,
        workspace_id=workspace_id,
        runs=org_runs,
        abort_states=_OPEN_DAG_STATES,
        session=session,
    )

    paused_schedule_ids: list[str] = []
    if pause_schedules:
        now_ms = now_epoch_ms()
        condition = (
            or_(
                ScheduleORM.organization_id == org_id_str,
                ScheduleORM.team_id.in_(team_ids),
            )
            if team_ids
            else ScheduleORM.organization_id == org_id_str
        )
        paused_schedule_ids = list(
            await session.scalars(
                update(ScheduleORM)
                .where(condition, ScheduleORM.enabled.is_(True))
                .values(
                    enabled=False,
                    next_run_at_ms=None,
                    updated_at_ms=now_ms,
                    admission_revision=ScheduleORM.admission_revision + 1,
                )
                .returning(ScheduleORM.schedule_id)
                .execution_options(synchronize_session=False)
            )
        )
        if paused_schedule_ids:
            await session.commit()

    return StopOrganizationResponse(
        organization_id=org_id_str,
        aborted_dag_run_ids=aborted_ids,
        paused_schedule_ids=paused_schedule_ids,
    )


async def _clean_deleted_team_rows(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    schedule_condition: ColumnElement[bool],
    team_dag_runs: list[DagRunSchema],
) -> None:
    """Clean Console references after Orchestration has deleted the Team and its staffed runs.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        schedule_condition: Verified Team scope, restricted to the Organization on replay.
        team_dag_runs: Team runs observed before deletion.
    """
    schedules = select(ScheduleORM.schedule_id).where(schedule_condition)
    meetings = (
        select(ScheduleORM.source_session_id)
        .where(schedule_condition, ScheduleORM.source_session_id.is_not(None))
        .union(
            select(ScheduledOccurrenceORM.execution_id).where(
                ScheduledOccurrenceORM.schedule_id.in_(schedules),
                ScheduledOccurrenceORM.execution_kind == ScheduleExecutionKindEnum.DISCUSSION.value,
                ScheduledOccurrenceORM.execution_id.is_not(None),
            )
        )
    )
    discussion_ids = [key for key in await session.scalars(meetings) if key]
    if discussion_ids:
        # Keep retry evidence without holding a database connection during network waits.
        await session.commit()
        discussion_app = ConsoleDiscussionApplication(orchestration_calling=orchestration_calling)
        for disc_id in discussion_ids:
            try:
                await discussion_app.delete_session(session_id=disc_id)
            except BaseExcept, OrchestrationExcept:
                continue

    # Admission locks the schedule before inserting its occurrence. Take locks in the same order.
    schedule_ids = list(
        await session.scalars(
            delete(ScheduleORM).where(schedule_condition).returning(ScheduleORM.schedule_id)
        )
    )
    dag_run_ids = {str(run.dag_run_id) for run in team_dag_runs}
    for batch in batched(schedule_ids, _DELETE_BATCH_SIZE, strict=False):
        removed = (
            delete(ScheduledOccurrenceORM)
            .where(ScheduledOccurrenceORM.schedule_id.in_(batch))
            .returning(ScheduledOccurrenceORM.execution_kind, ScheduledOccurrenceORM.execution_id)
            .cte()
        )
        dag_run_ids.update(
            await session.scalars(
                select(removed.c.execution_id).where(
                    removed.c.execution_kind == ScheduleExecutionKindEnum.DAG.value,
                    removed.c.execution_id.is_not(None),
                )
            )
        )
    for batch in batched(sorted(dag_run_ids), _DELETE_BATCH_SIZE, strict=False):
        await hard_delete_console_dag_run_rows(session=session, dag_run_ids=batch)
    for batch in batched(discussion_ids, _DELETE_BATCH_SIZE, strict=False):
        await hard_delete_console_discussion_rows(session=session, session_ids=batch)
    await session.commit()


async def cascade_delete_organization_team(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    organization_id: UUID,
    team_id: UUID,
    request: OrganizationTeamDeleteRequest,
) -> OrchestrationOutcomeDto[OrganizationTeamMutationResponseDict] | None:
    """Abort the Team's open DAGs, delete it on Orchestration, and cascade-clean Console rows.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        organization_id: Target Native Organization UUID.
        team_id: Target Organization Team UUID to delete.
        request: Validated OrganizationTeamDeleteRequest carrying expected revision.
    Return:
        Original OrchestrationOutcomeDto from backend ``delete_team``, or None when the Team was
        already gone and only the Console rows were left to clean.
    """
    team_id_str = str(team_id)
    ledger = await _fetch_org_ledger(
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )
    workspace_id = _require_organization_workspace_id(workspace_id=ledger.organization.workspace_id)
    team_dag_runs: list[DagRunSchema] = []
    if any(entry.team.team_id == team_id for entry in ledger.teams):
        team_dag_runs = await _list_team_dag_runs_for_delete(
            orchestration_calling=orchestration_calling,
            workspace_id=workspace_id,
            team_id=team_id,
        )
        await _abort_dag_runs(
            orchestration_calling=orchestration_calling,
            workspace_id=workspace_id,
            runs=team_dag_runs,
            abort_states=_DELETE_ABORT_DAG_STATES,
            session=session,
        )

    outcome = await OrganizationNativeApplication(calling=orchestration_calling).delete_team(
        organization_id=organization_id,
        team_id=team_id,
        request=request,
    )
    schedule_condition = ScheduleORM.team_id == team_id_str
    is_already_gone = outcome.status_code == status.HTTP_404_NOT_FOUND
    if is_already_gone:
        ledger = await _fetch_org_ledger(
            orchestration_calling=orchestration_calling,
            organization_id=organization_id,
        )
        if any(entry.team.team_id == team_id for entry in ledger.teams):
            return outcome
        # The Team may belong to another Organization, whose schedules must stay.
        schedule_condition = and_(
            schedule_condition, ScheduleORM.organization_id == str(organization_id)
        )
    elif outcome.body_kind is not UpstreamReplyKind.RESULT:
        return outcome

    await _clean_deleted_team_rows(
        session=session,
        orchestration_calling=orchestration_calling,
        schedule_condition=schedule_condition,
        team_dag_runs=team_dag_runs,
    )
    return None if is_already_gone else outcome
