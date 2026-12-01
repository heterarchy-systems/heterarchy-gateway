"""Typed admission failures returned before an SSE response starts."""

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationBackendErrorDto,
)
from app.orchestration.application.inner_dto.types.orchestration_outcome_types import (
    OrchestrationBackendErrorDict,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
)
from app.shared.types.http_types import ResponseModels, build_sse_stream_responses


class OrchestrationRealtimeAdmissionError(Exception):
    """Retain the source HTTP status, error body, and optional retry guidance."""

    def __init__(
        self,
        status_code: int,
        error: OrchestrationBackendErrorDto,
        retry_after: str | None,
    ) -> None:
        """Keep source admission details for the composition-root handler.

        Args:
            status_code: Original Orchestration admission status.
            error: Validated backend-owned error fields.
            retry_after: Source retry guidance, when present.
        Return:
            None.
        """
        self.status_code = status_code
        self.error = error
        self.retry_after = retry_after
        super().__init__(error.message)

    def to_dict(self) -> OrchestrationBackendErrorDict:
        """Serialize the source error body without adding Gateway fields.

        Args:
            None.
        Return:
            Typed backend-owned admission error.
        """
        result = self.error.to_dict()
        return result


REALTIME_RESPONSES: ResponseModels = build_sse_stream_responses(
    description="Scoped realtime event stream.",
    error_responses=ORCHESTRATION_ERROR_RESPONSES,
)

SNAPSHOT_OUTPUT_STREAM_RESPONSES: ResponseModels = build_sse_stream_responses(
    description="Execution snapshot catch-up and live output SSE stream.",
    error_responses=ORCHESTRATION_ERROR_RESPONSES,
)
