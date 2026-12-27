"""Typed execution snapshot HTTP contracts."""

from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from app.orchestration.application.autonomy.autonomy_snapshot_app import AutonomySnapshotApplication
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.exceptions.realtime_exceptions import SNAPSHOT_OUTPUT_STREAM_RESPONSES
from app.orchestration.realtime.snapshot_output_sse import (
    SnapshotOutputStreamingResponse,
    open_snapshot_output_stream,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    PurgeExecutionSnapshotsRequest,
    PurgeExecutionSnapshotsResponse,
)
from app.orchestration.schema.types.autonomy_types import SnapshotUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.autonomy_filter import (
    ExecutionSnapshotOutputStreamFilter,
)
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/workspaces",
    tags=["orchestration-autonomy"],
    route_class=DishkaRoute,
)


@router.get(
    "/{workspace_id}/execution-snapshots/{snapshot_id}/output-stream",
    response_class=SnapshotOutputStreamingResponse,
    status_code=status.HTTP_200_OK,
    responses=SNAPSHOT_OUTPUT_STREAM_RESPONSES,
)
async def stream_execution_snapshot_output_route(
    workspace_id: UUID,
    snapshot_id: SnapshotUUID,
    request: Request,
    filters: Annotated[ExecutionSnapshotOutputStreamFilter, Query()],
    calling: FromDishka[OrchestrationCalling],
) -> StreamingResponse:
    """Stream catch-up output and live deltas for a source-verified snapshot.

    Args:
        workspace_id: Workspace identity selected by the route path.
        snapshot_id: Execution snapshot identity selected by the route path.
        request: Incoming request retaining duplicate/unknown query parameters.
        filters: Verified 5-field attempt key and non-negative ``fromOffset``.
        calling: Request-scoped Orchestration caller carrying authorization.
    Return:
        Streaming SSE response with source-owned pre-stream error propagation.
    """
    query = checked_query_filter(request=request, filters=filters)
    result = await open_snapshot_output_stream(
        orchestration_calling=calling,
        workspace_id=workspace_id,
        snapshot_id=snapshot_id,
        filters=query,
    )
    return result


@router.post(
    "/{workspace_id}/execution-snapshots/purge",
    response_model=PurgeExecutionSnapshotsResponse | OrchestrationBackendErrorResponse,
    status_code=status.HTTP_200_OK,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def purge_execution_snapshots_route(
    workspace_id: UUID,
    payload: PurgeExecutionSnapshotsRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> PurgeExecutionSnapshotsResponse | OrchestrationBackendErrorResponse:
    """Purge retained execution snapshot output buffers for a workspace.

    Args:
        workspace_id: Workspace identity selected by the URL path.
        payload: Strict snapshot IDs and/or DAG-run ID purge request.
        response: FastAPI response whose status follows the source.
        calling: Request-scoped Orchestration caller.
    Return:
        Typed purge count receipt or backend error response.
    """
    outcome = await AutonomySnapshotApplication(
        orchestration_calling=calling
    ).purge_execution_snapshots(workspace_id=workspace_id, request=payload)
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=PurgeExecutionSnapshotsResponse,
        workspace_id=workspace_id,
    )
    return result
