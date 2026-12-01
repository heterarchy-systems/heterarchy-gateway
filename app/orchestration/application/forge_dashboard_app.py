"""Read-only Gateway pass-throughs for Forge Goal and DAG dashboard state."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.autonomy.autonomy_scope_app import (
    scope_dto_from_schema,
)
from app.orchestration.application.inner_dto.forge_dashboard_inner_dto import (
    ForgeDagProgressRequestDto,
    ForgeGoalListRequestDto,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.schema.forge_dashboard.orchestration_forge_dashboard_schema import (
    ForgeDagProgressRequest,
    ForgeDagProgressResponse,
    ForgeGoalListRequest,
    ForgeGoalListResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.orchestration.forge_dashboard_enums import (
    DashboardDagNodeStatusEnum,
)

_MAX_GOAL_LIST_RESULTS = 100


def _parse_goal_list_response(
    payload: JsonValue,
    expected_workspace_id: UUID,
) -> ForgeGoalListResponse:
    """Validate Goal identity and source bounds before exposing the response.

    Args:
        payload: Untrusted Orchestration JSON body.
        expected_workspace_id: Workspace selected by the request path.
    Return:
        Validated authoritative Goal choices.
    """
    response = ForgeGoalListResponse.model_validate(payload)
    goal_ids = {goal.goal_id for goal in response.goals}
    if len(response.goals) > _MAX_GOAL_LIST_RESULTS or len(goal_ids) != len(response.goals):
        raise ValueError("Goal list exceeds its source bound or repeats a Goal identity")
    if any(goal.workspace_id != expected_workspace_id for goal in response.goals):
        raise ValueError("Goal list contains a Goal from another Workspace")
    return response


def _counts_match_nodes(response: ForgeDagProgressResponse) -> bool:
    """Confirm the source status counts describe the returned node projection.

    Args:
        response: Validated DAG progress response.
    Return:
        Whether every status count matches the node list.
    """
    return (
        response.counts.pending
        == sum(1 for node in response.nodes if node.status == DashboardDagNodeStatusEnum.PENDING)
        and response.counts.running
        == sum(1 for node in response.nodes if node.status == DashboardDagNodeStatusEnum.RUNNING)
        and response.counts.stopped
        == sum(1 for node in response.nodes if node.status == DashboardDagNodeStatusEnum.STOPPED)
        and response.counts.verified
        == sum(1 for node in response.nodes if node.status == DashboardDagNodeStatusEnum.VERIFIED)
        and response.counts.failed
        == sum(1 for node in response.nodes if node.status == DashboardDagNodeStatusEnum.FAILED)
        and response.counts.unknown
        == sum(1 for node in response.nodes if node.status == DashboardDagNodeStatusEnum.UNKNOWN)
    )


def _parse_dag_progress_response(
    payload: JsonValue,
    expected_workspace_id: UUID,
    expected_activity_id: UUID,
    expected_goal_id: UUID,
) -> ForgeDagProgressResponse:
    """Validate all selector identities and counts before exposing progress.

    Args:
        payload: Untrusted Orchestration JSON body.
        expected_workspace_id: Workspace selected by the request path.
        expected_activity_id: Activity selected by the request body.
        expected_goal_id: Goal selected by the request body.
    Return:
        Validated identity-bound DAG progress and canonical settlement.
    """
    response = ForgeDagProgressResponse.model_validate(payload)
    if (
        response.workspace_id != expected_workspace_id
        or response.activity_id != expected_activity_id
        or response.goal_id != expected_goal_id
    ):
        raise ValueError(
            "DAG progress response does not match the requested Workspace, Activity, and Goal"
        )
    if not _counts_match_nodes(response=response):
        raise ValueError("DAG progress counts do not match the returned node statuses")
    return response


class ForgeDashboardApplication:
    """Forward identity-scoped Forge dashboard reads to Orchestration."""

    def __init__(self, orchestration_calling: OrchestrationCalling) -> None:
        """Initialize the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Caller carrying this request's upstream authority.
        Return:
            None.
        """
        self._orchestration_calling = orchestration_calling

    async def list_goals(
        self,
        workspace_id: UUID,
        request: ForgeGoalListRequest,
    ) -> OrchestrationOutcomeDto[ForgeGoalListResponse]:
        """Read bounded Goal choices for one exact Activity.

        Args:
            workspace_id: Workspace identity selected by the public route.
            request: Validated Activity selector.
        Return:
            Source status and identity-checked Goal choices.
        """
        scope = scope_dto_from_schema(schema=request.scope)
        command = ForgeGoalListRequestDto(
            scope=scope,
            session_id=request.session_id,
            activity_id=request.activity_id,
            limit=request.limit,
        )
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/internal/v1/workspaces/{workspace_id}/forge/goal-list",
            parse_result=partial(_parse_goal_list_response, expected_workspace_id=workspace_id),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result

    async def fetch_dag_progress(
        self,
        workspace_id: UUID,
        request: ForgeDagProgressRequest,
    ) -> OrchestrationOutcomeDto[ForgeDagProgressResponse]:
        """Read exact DAG node progress and separate canonical settlement state.

        Args:
            workspace_id: Workspace identity selected by the public route.
            request: Validated Activity and Goal selector.
        Return:
            Source status and identity-checked DAG progress.
        """
        scope = scope_dto_from_schema(schema=request.scope)
        command = ForgeDagProgressRequestDto(
            scope=scope,
            session_id=request.session_id,
            activity_id=request.activity_id,
            goal_id=request.goal_id,
        )
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/internal/v1/workspaces/{workspace_id}/forge/dag-progress",
            parse_result=partial(
                _parse_dag_progress_response,
                expected_workspace_id=workspace_id,
                expected_activity_id=request.activity_id,
                expected_goal_id=request.goal_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result
