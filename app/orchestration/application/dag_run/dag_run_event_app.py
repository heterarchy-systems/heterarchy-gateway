"""Pure request forwarding and source-contract checks for DAG-run event APIs."""

from functools import partial
from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.schedule.console_schedule_approval_app import (
    clear_parked_schedule_occurrences_for_dag_run,
    clear_parked_schedule_occurrences_in_session,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.dag_run.dag_run_event_parsers import (
    parse_abort_result,
    parse_convergence_result,
    parse_events_page_result,
    parse_panel_result,
    parse_post_event_result,
    parse_settlement_result,
    parse_verdict_result,
    validate_panel_status,
    validate_post_event_status,
    validate_verdict_status,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_event_types import (
    ConvergeDagRunResponseDict,
    DagRunEventsPageResponseDict,
    PostDagRunEventResponseDict,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunDict,
    DagRunVerdictDict,
    DagRunVerificationPanelDict,
)
from app.orchestration.application.orchestration_command_utils import (
    ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
    execute_orchestration_operation,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_event_schema import (
    AbortDagRunRequest,
    ConvergeDagRunRequest,
    CreateDagRunVerificationPanelRequest,
    PostDagRunEventRequest,
    RecordDagRunVerdictRequest,
    SettleDagRunRequest,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.orchestration_filter import DagRunEventsFilter
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind


class DagRunEventApplication:
    """Execute and validate structured event posting and page reads."""

    def __init__(self, orchestration_calling: OrchestrationCalling) -> None:
        """Initialize the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Caller carrying this request's upstream authority.
        Return:
            None.
        """
        self._orchestration_calling = orchestration_calling

    async def post_event(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: PostDagRunEventRequest,
    ) -> OrchestrationOutcomeDto[PostDagRunEventResponseDict]:
        """Post or exactly replay one structured DAG-run event.

        Args:
            workspace_id: Workspace UUID selected by the public route.
            dag_run_id: DAG-run UUID selected by the public route.
            request: Strictly validated event command.
        Return:
            Source status and typed event response.
        """
        command = request.to_inner_dto()
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/events",
            parse_result=partial(
                parse_post_event_result,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
                expected_event_id=request.event_id,
                expected_author_member_id=request.author_member_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK, status.HTTP_201_CREATED),
            validate_result_status=validate_post_event_status,
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
        )
        return result

    async def fetch_events_page(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        filters: DagRunEventsFilter,
    ) -> OrchestrationOutcomeDto[DagRunEventsPageResponseDict]:
        """Read one bounded source events page after an exact cursor.

        Args:
            workspace_id: Workspace UUID selected by the public route.
            dag_run_id: DAG-run UUID selected by the public route.
            filters: Checked cursor and page limit query.
        Return:
            Source status and ordered typed events page.
        """
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="GET",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/events",
            parse_result=partial(
                parse_events_page_result,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
                filters=filters,
            ),
            params=filters.to_query_params(),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            body=None,
            validate_result_status=None,
        )
        return result


class DagRunVerificationApplication:
    """Execute source panel creation and verdict recording operations."""

    def __init__(self, orchestration_calling: OrchestrationCalling) -> None:
        """Initialize the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Caller carrying this request's upstream authority.
        Return:
            None.
        """
        self._orchestration_calling = orchestration_calling

    async def create_panel(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: CreateDagRunVerificationPanelRequest,
    ) -> OrchestrationOutcomeDto[DagRunVerificationPanelDict]:
        """Create or exactly replay one verification panel.

        Args:
            workspace_id: Workspace UUID selected by the public route.
            dag_run_id: DAG-run UUID selected by the public route.
            request: Strictly validated panel command.
        Return:
            Source status and typed verification panel.
        """
        command = request.to_inner_dto()
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/panels",
            parse_result=partial(
                parse_panel_result,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
                expected_required_quorum=request.required_quorum,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK, status.HTTP_201_CREATED),
            validate_result_status=validate_panel_status,
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
        )
        return result

    async def record_verdict(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: RecordDagRunVerdictRequest,
    ) -> OrchestrationOutcomeDto[DagRunVerdictDict]:
        """Record or exactly replay one immutable verifier verdict.

        Args:
            workspace_id: Workspace UUID selected by the public route.
            dag_run_id: DAG-run UUID selected by the public route.
            request: Strictly validated verdict command.
        Return:
            Source status and typed verifier verdict.
        """
        command = request.to_inner_dto()
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/verdicts",
            parse_result=partial(
                parse_verdict_result,
                expected_request_id=request.request_id,
                expected_dag_run_id=dag_run_id,
                expected_verifier_member_id=request.verifier_member_id,
                expected_panel_id=request.panel_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK, status.HTTP_201_CREATED),
            validate_result_status=validate_verdict_status,
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
        )
        return result


class DagRunConvergenceApplication:
    """Execute convergence, settlement and abort operations."""

    def __init__(self, orchestration_calling: OrchestrationCalling) -> None:
        """Initialize the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Caller carrying this request's upstream authority.
        Return:
            None.
        """
        self._orchestration_calling = orchestration_calling

    async def converge(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: ConvergeDagRunRequest,
        *,
        database: ConsoleDatabase,
    ) -> OrchestrationOutcomeDto[ConvergeDagRunResponseDict]:
        """Record candidate digests and validate the source run echo.

        Args:
            workspace_id: Workspace UUID selected by the public route.
            dag_run_id: DAG-run UUID selected by the public route.
            request: Strictly validated convergence command.
            database: ConsoleDatabase for clearing linked parked schedule occurrences.
        Return:
            Source status and typed convergence response.
        """
        command = request.to_inner_dto()
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/converge",
            parse_result=partial(
                parse_convergence_result,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
            ),
            body=command.to_dict(),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
            validate_result_status=None,
        )
        if result.body_kind is UpstreamReplyKind.RESULT:
            await clear_parked_schedule_occurrences_for_dag_run(
                database=database,
                dag_run_id=dag_run_id,
                aborted=False,
            )
        return result

    async def settle(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: SettleDagRunRequest,
        *,
        database: ConsoleDatabase,
    ) -> OrchestrationOutcomeDto[ConvergeDagRunResponseDict]:
        """Settle a staged run and require the settled result.

        Args:
            workspace_id: Workspace UUID selected by the public route.
            dag_run_id: DAG-run UUID selected by the public route.
            request: Strictly validated settlement command.
            database: ConsoleDatabase for clearing linked parked schedule occurrences.
        Return:
            Source status and typed settled-run response.
        """
        command = request.to_inner_dto()
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/settle",
            parse_result=partial(
                parse_settlement_result,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
            ),
            body=command.to_dict(),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
            validate_result_status=None,
        )
        if result.body_kind is UpstreamReplyKind.RESULT:
            await clear_parked_schedule_occurrences_for_dag_run(
                database=database,
                dag_run_id=dag_run_id,
                aborted=False,
            )
        return result

    async def _send_abort(
        self,
        *,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: AbortDagRunRequest,
    ) -> OrchestrationOutcomeDto[DagRunDict]:
        """Submit POST /v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/abort.

        Args:
            workspace_id: Workspace UUID selected by the caller.
            dag_run_id: DAG-run UUID selected by the caller.
            request: Empty validated abort request.
        Return:
            Source status and typed aborted run.
        """
        command = request.to_inner_dto()
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/abort",
            parse_result=partial(
                parse_abort_result,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
            ),
            body=command.to_dict(),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
            validate_result_status=None,
        )
        return result

    async def abort(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: AbortDagRunRequest,
        *,
        database: ConsoleDatabase,
    ) -> OrchestrationOutcomeDto[DagRunDict]:
        """Abort a run and clear linked parked schedule occurrences via ConsoleDatabase.

        Args:
            workspace_id: Workspace UUID selected by the public route.
            dag_run_id: DAG-run UUID selected by the public route.
            request: Empty validated abort request.
            database: ConsoleDatabase for clearing linked parked schedule occurrences.
        Return:
            Source status and typed aborted run.
        """
        result = await self._send_abort(
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            request=request,
        )
        if result.body_kind is UpstreamReplyKind.RESULT:
            await clear_parked_schedule_occurrences_for_dag_run(
                database=database,
                dag_run_id=dag_run_id,
                aborted=True,
            )
        return result

    async def abort_in_session(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: AbortDagRunRequest,
        *,
        session: AsyncSession,
    ) -> OrchestrationOutcomeDto[DagRunDict]:
        """Abort a run and clear linked parked schedule occurrences within an open session.

        Args:
            workspace_id: Workspace UUID owning the run.
            dag_run_id: DAG-run UUID to abort.
            request: Empty validated abort request.
            session: Open async console database session for parked occurrence cleanup.
        Return:
            Source status and typed aborted run.
        """
        result = await self._send_abort(
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            request=request,
        )
        if result.body_kind is UpstreamReplyKind.RESULT:
            await clear_parked_schedule_occurrences_in_session(
                session=session,
                dag_run_id=dag_run_id,
                aborted=True,
            )
        return result
