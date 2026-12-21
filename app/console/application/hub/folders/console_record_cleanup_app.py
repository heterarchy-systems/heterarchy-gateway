"""Stop and delete DAG run and Discussion records with tombstoned console metadata."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.application.hub.schedule.console_schedule_approval_app import (
    clear_parked_schedule_occurrences_in_session,
)
from app.console.database.console_hub_orm import ConsoleItemMetaORM
from app.console.schema.hub.console_item_folder_schema import (
    DeleteDagRunRecordsRequest,
    DeleteDagRunRecordsResponse,
    DeleteDiscussionRecordsRequest,
    DeleteDiscussionRecordsResponse,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.autonomy.autonomy_snapshot_app import AutonomySnapshotApplication
from app.orchestration.application.dag_run.dag_run_event_app import DagRunConvergenceApplication
from app.orchestration.schema.dag_run.orchestration_dag_run_event_schema import AbortDagRunRequest
from app.orchestration.schema.execution.orchestration_execution_schema import (
    PurgeExecutionSnapshotsByDagRunRequest,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleItemKindEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind


async def tombstone_console_items(
    *,
    session: AsyncSession,
    workspace_id: str | None,
    items: list[tuple[str, str]],
    now_ms: int,
) -> None:
    """Mark console records deleted and drop their folder assignment (caller commits).

    Args:
        session: Open async console database session.
        workspace_id: Optional owning workspace identifier.
        items: Sequence of ``(item_kind, item_id)`` pairs to tombstone.
        now_ms: Current Unix epoch milliseconds.
    Return:
        None.
    """
    for item_kind, item_id in dict.fromkeys(items):
        existing = await session.get(ConsoleItemMetaORM, (item_kind, item_id))
        if existing is None:
            session.add(
                ConsoleItemMetaORM(
                    item_kind=item_kind,
                    item_id=item_id,
                    workspace_id=workspace_id,
                    custom_title=None,
                    is_favorite=False,
                    is_deleted=True,
                    parent_item_id=None,
                    execution_mode=None,
                    folder_id=None,
                    updated_at_ms=now_ms,
                )
            )
        else:
            existing.is_deleted = True
            existing.folder_id = None
            existing.updated_at_ms = now_ms


class ConsoleRecordCleanupApplication:
    """Stop and delete DAG run and Discussion records on behalf of a person or an agent."""

    def __init__(
        self, *, session: AsyncSession, orchestration_calling: OrchestrationCalling
    ) -> None:
        """Bind the request-scoped database session and Orchestration caller.

        Args:
            session: Open async console database session.
            orchestration_calling: Request-scoped Orchestration caller.
        Return:
            None.
        """
        self._session = session
        self._calling = orchestration_calling

    async def stop_dag_run(self, *, workspace_id: UUID, dag_run_id: UUID) -> bool:
        """Abort one DAG run; an already-terminal run is left untouched.

        Args:
            workspace_id: Workspace UUID owning the run.
            dag_run_id: DAG run UUID to abort.
        Return:
            True when Orchestration accepted the abort, False when the run was not open.
        """
        outcome = await DagRunConvergenceApplication(orchestration_calling=self._calling).abort(
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            request=AbortDagRunRequest(),
        )
        result = outcome.body_kind is UpstreamReplyKind.RESULT
        if result:
            await clear_parked_schedule_occurrences_in_session(
                session=self._session,
                dag_run_id=dag_run_id,
                aborted=True,
            )
        return result

    async def delete_dag_runs(
        self, *, payload: DeleteDagRunRecordsRequest
    ) -> DeleteDagRunRecordsResponse:
        """Stop open runs, tombstone their records, and purge retained snapshot outputs.

        Args:
            payload: Workspace and DAG run UUIDs to delete.
        Return:
            DeleteDagRunRecordsResponse listing deleted and stopped runs.
        """
        run_ids = list(dict.fromkeys(payload.dag_run_ids))
        aborted: list[str] = []
        for run_id in run_ids:
            try:
                if await self.stop_dag_run(workspace_id=payload.workspace_id, dag_run_id=run_id):
                    aborted.append(str(run_id))
            except BaseExcept, OrchestrationExcept:
                continue
        items: list[tuple[str, str]] = []
        for run_id in run_ids:
            items.append((ConsoleItemKindEnum.DAG.value, str(run_id)))
            items.append((ConsoleItemKindEnum.DAG.value, f"dag-run-{run_id}"))
            items.append((ConsoleItemKindEnum.THREAD.value, f"exec-{run_id}"))
        await tombstone_console_items(
            session=self._session,
            workspace_id=str(payload.workspace_id),
            items=items,
            now_ms=now_epoch_ms(),
        )
        await self._session.commit()
        snapshot_app = AutonomySnapshotApplication(orchestration_calling=self._calling)
        for run_id in run_ids:
            try:
                await snapshot_app.purge_execution_snapshots(
                    workspace_id=payload.workspace_id,
                    request=PurgeExecutionSnapshotsByDagRunRequest(dagRunId=run_id),
                )
            except BaseExcept, OrchestrationExcept:
                continue
        result = DeleteDagRunRecordsResponse(
            deleted_dag_run_ids=[str(run_id) for run_id in run_ids],
            aborted_dag_run_ids=aborted,
        )
        return result

    async def stop_discussion(self, *, session_id: str) -> str:
        """Stop one running Discussion session.

        Args:
            session_id: Discussion session ID.
        Return:
            Resulting session lifecycle status.
        """
        stopped = await ConsoleDiscussionApplication(
            orchestration_calling=self._calling
        ).stop_session(session_id=session_id)
        result = str(stopped.status)
        return result

    async def delete_discussions(
        self, *, payload: DeleteDiscussionRecordsRequest
    ) -> DeleteDiscussionRecordsResponse:
        """Delete Discussion sessions upstream (cancelling active ones) and tombstone them.

        Args:
            payload: Discussion session IDs to delete.
        Return:
            DeleteDiscussionRecordsResponse listing deleted sessions.
        """
        session_ids = list(
            dict.fromkeys(item.strip() for item in payload.session_ids if item.strip())
        )
        discussion_app = ConsoleDiscussionApplication(orchestration_calling=self._calling)
        for session_id in session_ids:
            try:
                await discussion_app.delete_session(session_id=session_id)
            except BaseExcept, OrchestrationExcept:
                continue
        await tombstone_console_items(
            session=self._session,
            workspace_id=payload.workspace_id,
            items=[(ConsoleItemKindEnum.DISCUSSION.value, item) for item in session_ids],
            now_ms=now_epoch_ms(),
        )
        await self._session.commit()
        result = DeleteDiscussionRecordsResponse(deleted_session_ids=session_ids)
        return result
