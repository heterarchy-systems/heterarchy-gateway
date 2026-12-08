"""Parse and forward Orchestration DAG-run turn operations without domain decisions."""

from dataclasses import replace
from functools import partial
from uuid import UUID

from fastapi import status

from app.orchestration.application.dag_run.dag_run_turn_parsers import (
    parse_dispatch_result,
    parse_model_switch_result,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_turn_inner_dto import (
    DispatchDagRunTurnCommandDto,
    SwitchDagRunMemberModelCommandDto,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_turn_types import (
    DagRunModelSwitchResponseDict,
    DispatchDagRunTurnResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
    execute_orchestration_operation,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_turn_schema import (
    DispatchDagRunTurnRequest,
    DispatchDagRunTurnWithSubagentsRequest,
    SwitchDagRunMemberModelRequest,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.types.upstream_exchange import UpstreamExchangePolicy


def build_dispatch_exchange_policy(
    request: DispatchDagRunTurnRequest,
    timeout_floor_seconds: float,
) -> UpstreamExchangePolicy:
    """Build request-local byte bounds without a wall-clock turn execution timeout.

    Args:
        request: Strictly validated dispatch request.
        timeout_floor_seconds: Unused baseline retained for caller signature stability.
    Return:
        Policy with DAG-run byte caps and unbounded read/write turn wait.
    """
    _ = (request, timeout_floor_seconds)
    result = replace(
        ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
        timeout_seconds=None,
        unbounded_read_timeout=True,
    )
    return result


class DagRunTurnApplication:
    """Execute request-scoped DAG-run turn calls and validate source readbacks."""

    def __init__(self, orchestration_calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Caller carrying request authority and transport.
        Return:
            None.
        """
        self._orchestration_calling = orchestration_calling

    async def dispatch_turn(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        member_id: UUID,
        request: DispatchDagRunTurnRequest,
        timeout_floor_seconds: float,
    ) -> OrchestrationOutcomeDto[DispatchDagRunTurnResponseDict]:
        """Dispatch one member turn under the request-local phase deadline.

        Args:
            workspace_id: Workspace identity selected by the route.
            dag_run_id: DAG-run identity selected by the route.
            member_id: Member identity selected by the route.
            request: Strict source-compatible dispatch request.
            timeout_floor_seconds: Runtime-configured HTTP timeout baseline.
        Return:
            Original HTTP status and typed dispatch result or backend error.
        """
        allow_subagents = (
            request.allow_subagents
            if isinstance(request, DispatchDagRunTurnWithSubagentsRequest)
            else False
        )
        command = DispatchDagRunTurnCommandDto(
            snapshot_request_id=request.snapshot_request_id,
            snapshot_id=request.snapshot_id,
            activity_id=request.activity_id,
            default_worktree_path=request.default_worktree_path,
            lease_id=request.lease_id,
            lease_revision=request.lease_revision,
            lease_expires_at_ms=request.lease_expires_at_ms,
            mcp_grant=request.mcp_grant.to_inner_dto() if request.mcp_grant is not None else None,
            permissions=request.permissions.to_inner_dto(),
            timeouts=request.timeouts.to_inner_dto(),
            dispatched_at_ms=request.dispatched_at_ms,
            clean_exit_output_commit_oid=request.clean_exit_output_commit_oid,
            clean_exit_output_tree_blake3_hex=request.clean_exit_output_tree_blake3_hex,
            forge_session_id=request.forge_session_id,
            allow_subagents=allow_subagents,
        )
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/members/{member_id}/turns/dispatch",
            parse_result=partial(
                parse_dispatch_result,
                workspace_id=workspace_id,
                dag_run_id=dag_run_id,
                member_id=member_id,
                snapshot_id=request.snapshot_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
            exchange_policy=build_dispatch_exchange_policy(
                request=request, timeout_floor_seconds=timeout_floor_seconds
            ),
        )
        return result

    async def switch_member_model(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        member_id: UUID,
        request: SwitchDagRunMemberModelRequest,
    ) -> OrchestrationOutcomeDto[DagRunModelSwitchResponseDict]:
        """Switch one quota-suspended member to a source-supported Profile target.

        Args:
            workspace_id: Workspace identity selected by the route.
            dag_run_id: DAG-run identity selected by the route.
            member_id: Member identity selected by the route.
            request: Strict source-compatible model-switch request.
        Return:
            Original HTTP status and typed model-switch result or backend error.
        """
        command = SwitchDagRunMemberModelCommandDto(
            new_profile_id=request.new_profile_id,
            request_id=request.request_id,
            profile_id=request.profile_id,
            expected_profile_revision=request.expected_profile_revision,
            new_preference=(
                request.new_preference.to_inner_dto()
                if request.new_preference is not None
                else None
            ),
        )
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/members/{member_id}/model-switch",
            parse_result=partial(
                parse_model_switch_result,
                workspace_id=workspace_id,
                dag_run_id=dag_run_id,
                member_id=member_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
        )
        return result
