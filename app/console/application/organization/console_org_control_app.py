"""Organization/Team emergency stop controls and cascade team deletion orchestration."""

from uuid import UUID

from fastapi import status
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.application.hub.folders.console_record_cleanup_app import (
    tombstone_console_items,
)
from app.console.application.hub.schedule.console_schedule_approval_app import (
    clear_parked_schedule_occurrences_in_session,
)
from app.console.application.organization.console_org_cleanup_app import (
    purge_unlocked_orchestration_team_rows,
)
from app.console.database.console_hub_orm import (
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.exceptions.console_exceptions import console_not_found_error
from app.console.schema.hub.console_org_control_schema import (
    StopOrganizationResponse,
    StopOrganizationTeamResponse,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.autonomy.autonomy_snapshot_app import AutonomySnapshotApplication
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
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_event_schema import AbortDagRunRequest
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    DagRunInspectionResponse,
    DagRunListResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import DagRunSchema
from app.orchestration.schema.execution.orchestration_execution_schema import (
    PurgeExecutionSnapshotsByDagRunRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationTeamDeleteRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationLedgerResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.filter_module.orchestration_filter import (
    MAX_DAG_RUN_LIST_SIZE,
    DagRunListFilter,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ConsoleItemKindEnum,
    ScheduleExecutionKindEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import DagRunStateEnum

_OPEN_DAG_STATES: tuple[str, ...] = (
    DagRunStateEnum.ACTIVE.value,
    DagRunStateEnum.CONVERGING.value,
    DagRunStateEnum.REPLAN_REQUESTED.value,
    DagRunStateEnum.HUMAN_REVIEW.value,
)


def _raise_on_upstream_rejection[ResultDictT](
    *,
    outcome: OrchestrationOutcomeDto[ResultDictT],
) -> None:
    """Raise OrchestrationExcept preserving status and domain code when upstream rejects.

    Args:
        outcome: Typed Orchestration outcome from an upstream call.
    Return:
        None when the upstream call succeeded.
    Raises:
        OrchestrationExcept: Upstream returned a domain error payload.
    """
    if outcome.body_kind is UpstreamReplyKind.ERROR:
        rejection = OrchestrationBackendErrorResponse.model_validate(outcome.response)
        raise OrchestrationExcept(
            status_code=outcome.status_code,
            code=rejection.code,
            message=rejection.message,
            retryable=rejection.retryable,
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
    _raise_on_upstream_rejection(outcome=outcome)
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
        _raise_on_upstream_rejection(outcome=outcome)
    return list(DagRunListResponse.model_validate(outcome.response).runs)


async def _abort_dag_runs(
    *,
    orchestration_calling: OrchestrationCalling,
    workspace_id: UUID,
    runs: list[DagRunSchema],
    session: AsyncSession | None = None,
) -> list[str]:
    """Abort open runs and list only those confirmed aborted by this request.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
        workspace_id: Target workspace UUID.
        runs: Matching DAG-run records to inspect and abort when open.
        session: Optional Console session used to clear linked parked schedule occurrences.
    Return:
        Ordered list of newly confirmed aborted DAG-run UUID strings. Terminal 409 readbacks
        are omitted.
    """
    convergence_app = DagRunConvergenceApplication(orchestration_calling=orchestration_calling)
    dag_run_app = DagRunApplication(calling=orchestration_calling)
    aborted: list[str] = []
    for run in runs:
        if str(run.state) not in _OPEN_DAG_STATES:
            continue
        outcome = await convergence_app.abort(
            workspace_id=workspace_id,
            dag_run_id=run.dag_run_id,
            request=AbortDagRunRequest(),
        )
        if outcome.status_code == status.HTTP_409_CONFLICT:
            readback = await dag_run_app.inspect_dag_run(
                workspace_id=workspace_id,
                dag_run_id=run.dag_run_id,
            )
            _raise_on_upstream_rejection(outcome=readback)
            current_run = DagRunInspectionResponse.model_validate(readback.response).run
            if str(current_run.state) in _OPEN_DAG_STATES:
                if outcome.body_kind is UpstreamReplyKind.ERROR:
                    _raise_on_upstream_rejection(outcome=outcome)
                raise OrchestrationExcept(
                    status_code=status.HTTP_409_CONFLICT,
                    code="orchestration_invalid_payload",
                    message="DAG-run abort conflicted while the canonical run remains open",
                    retryable=False,
                    workspace_id=workspace_id,
                )
            continue

        if outcome.body_kind is not UpstreamReplyKind.RESULT:
            _raise_on_upstream_rejection(outcome=outcome)
        aborted_run = DagRunSchema.model_validate(outcome.response)
        if str(aborted_run.state) != DagRunStateEnum.ABORTED.value:
            raise OrchestrationExcept(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="orchestration_invalid_payload",
                message="Orchestration did not confirm the DAG run was aborted",
                retryable=False,
                workspace_id=workspace_id,
            )
        if session is not None:
            await clear_parked_schedule_occurrences_in_session(
                session=session,
                dag_run_id=run.dag_run_id,
                aborted=True,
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


async def cascade_delete_organization_team(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    organization_id: UUID,
    team_id: UUID,
    request: OrganizationTeamDeleteRequest,
) -> OrchestrationOutcomeDto[OrganizationTeamMutationResponseDict]:
    """Abort active team DAGs, delete team on Orchestration, and cascade-clean schedules/DAGs/discussions.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        organization_id: Target Native Organization UUID.
        team_id: Target Organization Team UUID to delete.
        request: Validated OrganizationTeamDeleteRequest carrying expected revision.
    Return:
        Original OrchestrationOutcomeDto from backend ``delete_team``.
    """
    team_id_str = str(team_id)
    ledger = await _fetch_org_ledger(
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )
    workspace_id = _require_organization_workspace_id(workspace_id=ledger.organization.workspace_id)
    all_runs = await _list_workspace_dag_runs(
        orchestration_calling=orchestration_calling,
        workspace_id=workspace_id,
    )
    team_dag_runs = [
        run for run in all_runs if run.team_id is not None and str(run.team_id) == team_id_str
    ]
    await _abort_dag_runs(
        orchestration_calling=orchestration_calling,
        workspace_id=workspace_id,
        runs=team_dag_runs,
        session=session,
    )

    outcome = await OrganizationNativeApplication(calling=orchestration_calling).delete_team(
        organization_id=organization_id,
        team_id=team_id,
        request=request,
    )
    if outcome.body_kind is not UpstreamReplyKind.RESULT:
        return outcome

    now_ms = now_epoch_ms()
    team_schedules = list(
        await session.scalars(select(ScheduleORM).where(ScheduleORM.team_id == team_id_str))
    )
    schedule_ids = [row.schedule_id for row in team_schedules]
    discussion_ids: set[str] = {
        row.source_session_id for row in team_schedules if row.source_session_id
    }
    if schedule_ids:
        occ_rows = list(
            await session.scalars(
                select(ScheduledOccurrenceORM).where(
                    ScheduledOccurrenceORM.schedule_id.in_(schedule_ids)
                )
            )
        )
        for occ in occ_rows:
            if (
                occ.execution_kind == ScheduleExecutionKindEnum.DISCUSSION.value
                and occ.execution_id
            ):
                discussion_ids.add(occ.execution_id)
        await session.execute(
            delete(ScheduledOccurrenceORM).where(
                ScheduledOccurrenceORM.schedule_id.in_(schedule_ids)
            )
        )
        await session.execute(delete(ScheduleORM).where(ScheduleORM.schedule_id.in_(schedule_ids)))

    meta_items: list[tuple[str, str]] = []
    for run in team_dag_runs:
        run_id_str = str(run.dag_run_id)
        meta_items.append((ConsoleItemKindEnum.DAG.value, run_id_str))
        meta_items.append((ConsoleItemKindEnum.DAG.value, f"dag-run-{run_id_str}"))
    for disc_id in discussion_ids:
        meta_items.append((ConsoleItemKindEnum.DISCUSSION.value, disc_id))

    await tombstone_console_items(
        session=session,
        workspace_id=str(workspace_id),
        items=meta_items,
        now_ms=now_ms,
    )
    await session.commit()

    if team_dag_runs:
        snapshot_app = AutonomySnapshotApplication(orchestration_calling=orchestration_calling)
        for run in team_dag_runs:
            try:
                await snapshot_app.purge_execution_snapshots(
                    workspace_id=workspace_id,
                    request=PurgeExecutionSnapshotsByDagRunRequest(dagRunId=run.dag_run_id),
                )
            except BaseExcept, OrchestrationExcept:
                continue

    if discussion_ids:
        discussion_app = ConsoleDiscussionApplication(orchestration_calling=orchestration_calling)
        for disc_id in discussion_ids:
            try:
                await discussion_app.delete_session(session_id=disc_id)
            except BaseExcept, OrchestrationExcept:
                continue

    await purge_unlocked_orchestration_team_rows(
        session=session,
        team_id=team_id,
        dag_run_ids=tuple(run.dag_run_id for run in team_dag_runs),
        discussion_session_ids=tuple(sorted(discussion_ids)),
    )
    return outcome
