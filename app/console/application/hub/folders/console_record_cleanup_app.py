"""Stop and authoritatively hard-delete DAG run, Discussion, and Organization records."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.application.organization.console_org_delete_app import hard_delete_organization
from app.console.database.console_item_cleanup_db import (
    hard_delete_console_dag_run_rows,
    hard_delete_console_discussion_rows,
)
from app.console.schema.hub.console_item_folder_schema import (
    DeleteDagRunRecordsRequest,
    DeleteDagRunRecordsResponse,
    DeleteDiscussionRecordsRequest,
    DeleteDiscussionRecordsResponse,
    DeleteOrganizationRecordsRequest,
    DeleteOrganizationRecordsResponse,
)
from app.orchestration.application.dag_run.dag_run_event_app import DagRunConvergenceApplication
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.schema.dag_run.orchestration_dag_run_event_schema import AbortDagRunRequest
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind


class ConsoleRecordCleanupApplication:
    """Stop and hard-delete DAG run, Discussion, and Organization records."""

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
        outcome = await DagRunConvergenceApplication(
            orchestration_calling=self._calling
        ).abort_in_session(
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            request=AbortDagRunRequest(),
            session=self._session,
        )
        result = outcome.body_kind is UpstreamReplyKind.RESULT
        return result

    async def delete_dag_runs(
        self, *, payload: DeleteDagRunRecordsRequest
    ) -> DeleteDagRunRecordsResponse:
        """Stop open runs, hard-delete them on Orchestration, and remove local metadata/refs.

        Args:
            payload: Workspace and DAG run UUIDs to delete.
        Return:
            DeleteDagRunRecordsResponse listing deleted and stopped runs.
        """
        run_ids = list(dict.fromkeys(payload.dag_run_ids))
        aborted: list[str] = []
        dag_run_app = DagRunApplication(calling=self._calling)
        for run_id in run_ids:
            try:
                if await self.stop_dag_run(workspace_id=payload.workspace_id, dag_run_id=run_id):
                    aborted.append(str(run_id))
            except BaseExcept, OrchestrationExcept:
                pass
            try:
                await dag_run_app.delete_dag_run(
                    workspace_id=payload.workspace_id,
                    dag_run_id=run_id,
                    session=self._session,
                )
            except BaseExcept, OrchestrationExcept:
                continue
        await hard_delete_console_dag_run_rows(
            session=self._session,
            dag_run_ids=run_ids,
        )
        await self._session.commit()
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
        """Delete Discussion sessions upstream (cancelling active ones) and remove local metadata.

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
        await hard_delete_console_discussion_rows(
            session=self._session,
            session_ids=session_ids,
        )
        await self._session.commit()
        result = DeleteDiscussionRecordsResponse(deleted_session_ids=session_ids)
        return result

    async def delete_organizations(
        self, *, payload: DeleteOrganizationRecordsRequest
    ) -> DeleteOrganizationRecordsResponse:
        """Authoritatively hard-delete Native Organizations preserving Agent Profiles & Presets.

        Args:
            payload: Organization UUIDs to hard-delete.
        Return:
            DeleteOrganizationRecordsResponse aggregating deleted orgs, runs, teams, and schedules.
        """
        org_ids = list(dict.fromkeys(payload.organization_ids))
        deleted_orgs: list[str] = []
        deleted_runs: list[str] = []
        deleted_teams: list[str] = []
        deleted_schedules: list[str] = []
        deleted_ceo_messages = 0
        for org_id in org_ids:
            receipt = await hard_delete_organization(
                session=self._session,
                orchestration_calling=self._calling,
                organization_id=org_id,
            )
            deleted_orgs.append(receipt.organization_id)
            deleted_runs.extend(receipt.deleted_dag_run_ids)
            deleted_teams.extend(receipt.deleted_team_ids)
            deleted_schedules.extend(receipt.deleted_schedule_ids)
            deleted_ceo_messages += receipt.deleted_ceo_message_count
        result = DeleteOrganizationRecordsResponse(
            deleted_organization_ids=deleted_orgs,
            deleted_dag_run_ids=list(dict.fromkeys(deleted_runs)),
            deleted_team_ids=list(dict.fromkeys(deleted_teams)),
            deleted_schedule_ids=list(dict.fromkeys(deleted_schedules)),
            deleted_ceo_message_count=deleted_ceo_messages,
        )
        return result
