"""Bounded on-demand DAG-run usage query."""

from functools import partial
from uuid import UUID

from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.orchestration_command_utils import (
    ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
    execute_orchestration_operation,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_usage_schema import (
    DagRunUsageResponse,
    UpstreamDagRunUsageResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling


class DagRunUsageApplication:
    """Forward the exact source usage response without changing its authority."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind one authenticated request-scoped Orchestration caller.

        Args:
            calling: Request-scoped authenticated Orchestration caller.
        Return:
            None.
        """
        self._calling = calling

    async def inspect_usage(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
    ) -> OrchestrationOutcomeDto[DagRunUsageResponse]:
        """Read capped usage receipts for one exact run.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            dag_run_id: DAG run selected by the Gateway path.
        Return:
            Source usage readback validated against both path identifiers.
        """
        path = f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/usage"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=path,
            parse_result=partial(
                parse_dag_run_usage,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
            ),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            body=None,
            params=None,
            validate_result_status=None,
        )
        return result


def parse_dag_run_usage(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
) -> DagRunUsageResponse:
    """Decode the strict source contract and reject cross-scope responses.

    Args:
        value: Untrusted JSON response from Orchestration.
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_dag_run_id: DAG run selected by the Gateway path.
    Return:
        Strictly validated usage readback.
    """
    parsed = UpstreamDagRunUsageResponse.model_validate(value)
    if parsed.workspace_id != expected_workspace_id or parsed.dag_run_id != expected_dag_run_id:
        raise ValueError("DAG-run usage response scope does not match the request")
    result = parsed.to_public_response()
    return result
