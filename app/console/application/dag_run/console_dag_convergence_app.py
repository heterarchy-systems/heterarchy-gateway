"""Application service projecting G4 bounded convergence rounds and #seq prompt receipts."""

from uuid import UUID

from fastapi import status

from app.console.schema.dag_run.console_dag_convergence_schema import (
    ConsoleDagRunConvergenceResponse,
    EdgeDispatchedPromptReceiptSchema,
)
from app.console.utils.discussion_upstream_utils import forward_orchestration_json
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.types.upstream_exchange import UpstreamExchangePolicy

_CONVERGENCE_EXCHANGE_POLICY = UpstreamExchangePolicy(
    max_response_bytes=2 * 1024 * 1024,
    max_request_bytes=128 * 1024,
    timeout_seconds=10.0,
    unbounded_read_timeout=False,
)


def _verify_convergence_scope(
    *,
    projection: ConsoleDagRunConvergenceResponse,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
) -> None:
    """Fail closed with HTTP 502 if upstream Orchestration returns a foreign convergence scope.

    Args:
        projection: Validated convergence response returned by Orchestration.
        expected_workspace_id: Workspace UUID from the public HTTP path.
        expected_dag_run_id: DAG-run UUID from the public HTTP path.
    """
    if (
        projection.workspace_id != expected_workspace_id
        or projection.dag_run_id != expected_dag_run_id
    ):
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ORCHESTRATION_INVALID_PAYLOAD",
            message=(
                "Upstream Orchestration convergence projection scope mismatch for "
                f"workspace '{expected_workspace_id}' and run '{expected_dag_run_id}'"
            ),
            retryable=False,
            workspace_id=None,
        )


def _verify_prompt_receipt_seq(
    *,
    receipt: EdgeDispatchedPromptReceiptSchema,
    expected_event_seq: int,
) -> None:
    """Fail closed with HTTP 502 if upstream Orchestration returns a mismatched #seq receipt.

    Args:
        receipt: Validated prompt receipt returned by Orchestration.
        expected_event_seq: Event sequence number requested on the public path.
    """
    if receipt.event_seq != expected_event_seq:
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ORCHESTRATION_INVALID_PAYLOAD",
            message=(
                f"Upstream Orchestration prompt receipt eventSeq {receipt.event_seq} "
                f"did not match requested #{expected_event_seq}"
            ),
            retryable=False,
            workspace_id=None,
        )


class ConsoleDagRunConvergenceApplication:
    """BFF service inspecting G4 convergence rounds and #seq edge prompt lineage."""

    def __init__(self, *, orchestration_calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Pooled caller carrying forwarded operator authorization.
        Return:
            None.
        """
        self._calling = orchestration_calling

    async def read_convergence_projection(
        self,
        *,
        workspace_id: UUID,
        dag_run_id: UUID,
    ) -> ConsoleDagRunConvergenceResponse:
        """Read and scope-verify bounded convergence rounds and prompt receipts for one DAG run.

        Args:
            workspace_id: Target Workspace UUID from the HTTP path.
            dag_run_id: Target DAG-run UUID from the HTTP path.
        Return:
            Validated ConsoleDagRunConvergenceResponse with round records and #seq receipts.
        """
        projection = await forward_orchestration_json(
            calling=self._calling,
            method="GET",
            path=f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/convergence",
            model=ConsoleDagRunConvergenceResponse,
            expected_statuses=(status.HTTP_200_OK,),
            policy=_CONVERGENCE_EXCHANGE_POLICY,
            body=None,
            params=None,
            normalizer=None,
        )
        _verify_convergence_scope(
            projection=projection,
            expected_workspace_id=workspace_id,
            expected_dag_run_id=dag_run_id,
        )
        result = projection
        return result

    async def read_edge_prompt_receipt(
        self,
        *,
        workspace_id: UUID,
        dag_run_id: UUID,
        event_seq: int,
    ) -> EdgeDispatchedPromptReceiptSchema:
        """Read and verify one immutable #seq edge prompt provenance receipt for a DAG run.

        Args:
            workspace_id: Target Workspace UUID from the HTTP path.
            dag_run_id: Target DAG-run UUID from the HTTP path.
            event_seq: Positive event sequence number (#seq) identifying the edge dispatch.
        Return:
            Validated EdgeDispatchedPromptReceiptSchema matching ``event_seq``.
        """
        receipt = await forward_orchestration_json(
            calling=self._calling,
            method="GET",
            path=(
                f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}"
                f"/events/{event_seq}/prompt-receipt"
            ),
            model=EdgeDispatchedPromptReceiptSchema,
            expected_statuses=(status.HTTP_200_OK,),
            policy=_CONVERGENCE_EXCHANGE_POLICY,
            body=None,
            params=None,
            normalizer=None,
        )
        _verify_prompt_receipt_seq(receipt=receipt, expected_event_seq=event_seq)
        result = receipt
        return result
