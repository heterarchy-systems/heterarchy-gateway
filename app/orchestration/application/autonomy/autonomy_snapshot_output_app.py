"""Upstream verification for execution-snapshot output streaming."""

from uuid import UUID

from fastapi import status
from pydantic import JsonValue, ValidationError

from app.orchestration.application.autonomy.autonomy_snapshot_app import (
    AutonomySnapshotApplication,
)
from app.orchestration.application.inner_dto.autonomy.autonomy_snapshot_output_inner_dto import (
    VerifiedExecutionSnapshotDto,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationBackendErrorDto,
)
from app.orchestration.exceptions.orchestration_exceptions import OrchestrationBackendErrorResponse
from app.orchestration.exceptions.realtime_exceptions import OrchestrationRealtimeAdmissionError
from app.orchestration.schema.autonomy.orchestration_autonomy_snapshot_schema import (
    SnapshotOutputChunkSchema,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.autonomy_filter import ExecutionSnapshotFilter
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.autonomy_enums import LaunchLedgerStatusEnum
from app.shared.types.upstream_exchange import DEFAULT_UPSTREAM_EXCHANGE_POLICY


class AutonomySnapshotOutputApplication:
    """Verify snapshot existence, auth, and workspace scope through Orchestration."""

    def __init__(self, orchestration_calling: OrchestrationCalling) -> None:
        """Initialize the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Caller carrying request authorization and transport.
        Return:
            None.
        """
        self._orchestration_calling = orchestration_calling

    async def read_output(
        self,
        *,
        workspace_id: UUID,
        snapshot_id: UUID,
        filters: ExecutionSnapshotFilter,
        from_offset: int,
    ) -> SnapshotOutputChunkSchema | None:
        """Read a source output range with the caller's exact snapshot fence.

        Args:
            workspace_id: Workspace identity used for source authorization.
            snapshot_id: Additional immutable snapshot identity fence.
            filters: Complete launch attempt key.
            from_offset: Requested UTF-8 byte cursor.
        Return:
            Validated range, or None when the upstream route is unavailable.
        """
        params = {**filters.to_query_params(), "fromOffset": str(from_offset)}
        response = await self._orchestration_calling.execute_json_exchange(
            method="GET",
            path=f"/internal/v1/workspaces/{workspace_id}/execution-snapshots/{snapshot_id}/output",
            params=params,
            body=None,
            policy=DEFAULT_UPSTREAM_EXCHANGE_POLICY,
        )
        result = _checked_output_response(
            status_code=response.status_code,
            payload=response.payload,
            snapshot_id=snapshot_id,
            from_offset=from_offset,
        )
        return result

    async def verify_snapshot(
        self,
        *,
        workspace_id: UUID,
        snapshot_id: UUID,
        filters: ExecutionSnapshotFilter,
    ) -> VerifiedExecutionSnapshotDto:
        """Verify an execution snapshot against the authoritative Orchestration readback.

        Args:
            workspace_id: Workspace identity selected by the route path.
            snapshot_id: Snapshot identity selected by the route path.
            filters: Canonical 5-field execution attempt key.
        Return:
            Verified snapshot identity and durable launch-ledger state.
        """
        outcome = await AutonomySnapshotApplication(
            orchestration_calling=self._orchestration_calling
        ).fetch_execution_snapshot(workspace_id=workspace_id, filters=filters)
        response_payload = outcome.response
        if outcome.body_kind is UpstreamReplyKind.ERROR or "record" not in response_payload:
            backend_error = OrchestrationBackendErrorResponse.model_validate(response_payload)
            raise OrchestrationRealtimeAdmissionError(
                status_code=outcome.status_code,
                error=backend_error.to_inner_dto(),
                retry_after=None,
            )
        record = response_payload["record"]
        if record is None or record["snapshotId"] != str(snapshot_id):
            raise OrchestrationRealtimeAdmissionError(
                status_code=status.HTTP_404_NOT_FOUND,
                error=OrchestrationBackendErrorDto(
                    code="execution_snapshot_not_found",
                    message="Execution snapshot was not found for the requested Workspace attempt",
                    retryable=False,
                ),
                retry_after=None,
            )
        ledger_state = record["state"]
        result = VerifiedExecutionSnapshotDto(
            snapshot_id=snapshot_id,
            workspace_id=workspace_id,
            status=LaunchLedgerStatusEnum(ledger_state["status"]),
            exit_code=ledger_state["exitCode"],
        )
        return result


def _checked_output_response(
    *, status_code: int, payload: JsonValue, snapshot_id: UUID, from_offset: int
) -> SnapshotOutputChunkSchema | None:
    """Validate source status and enforce exact snapshot and UTF-8 range identity."""
    match status_code:
        case status.HTTP_200_OK:
            try:
                chunk = SnapshotOutputChunkSchema.model_validate(payload)
            except ValidationError as error:
                raise _output_unavailable() from error
            if (
                chunk.snapshot_id != snapshot_id
                or chunk.start_offset != from_offset
                or chunk.offset - chunk.start_offset != len(chunk.text.encode("utf-8"))
                or (chunk.closed and chunk.truncated and chunk.offset == 0)
            ):
                raise _output_unavailable()
            return chunk
        case status.HTTP_401_UNAUTHORIZED | status.HTTP_403_FORBIDDEN:
            raise OrchestrationRealtimeAdmissionError(
                status_code=status_code,
                error=OrchestrationBackendErrorDto(
                    code="execution_output_access_denied",
                    message="Orchestration denied access to the selected snapshot output",
                    retryable=False,
                ),
                retry_after=None,
            )
        case status.HTTP_404_NOT_FOUND if payload in (
            None,
            {"detail": "not found"},
            {"detail": "Not Found"},
        ):
            return None
        case _:
            raise _output_unavailable()


def _output_unavailable() -> OrchestrationRealtimeAdmissionError:
    """Reject source failures and invalid output without fabricating completion."""
    return OrchestrationRealtimeAdmissionError(
        status_code=status.HTTP_502_BAD_GATEWAY,
        error=OrchestrationBackendErrorDto(
            code="execution_output_unavailable",
            message="Orchestration did not return a valid snapshot output range",
            retryable=True,
        ),
        retry_after=None,
    )
