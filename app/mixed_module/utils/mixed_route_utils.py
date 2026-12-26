"""Trace, cancellation, and HTTP response handling for Mixed routes."""

from uuid import uuid4

from fastapi import Request, Response, status
from fastapi.exceptions import RequestValidationError

from app.mixed_module.application.inner_dto.mixed_dependency_failure_inner_dto import (
    MixedDependencyFailureSetDto,
)
from app.mixed_module.application.mixed_application_utils import (
    dependency_failure_set,
    gateway_deadline_failure,
)
from app.mixed_module.exceptions.mixed_exceptions import (
    MixedDependencyFailureResponse,
)
from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.mixed_enums import MixedDependencyFailureTagEnum
from app.shared.ingredient_element.gateway.request_trace_enums import (
    UpstreamOutcome,
)
from app.shared.tracing.request_trace import RequestTrace, TraceStore
from app.shared.types.upstream_payload import model_to_json_value
from app.shared.utils.query_validation import checked_query_filter


def start_mixed_trace(*, response: Response) -> RequestTrace:
    """Create a correlated request trace and propagate X-Trace-ID onto the response.

    Args:
        response: Outgoing FastAPI response receiving X-Trace-ID.
    Return:
        Fresh RequestTrace bound to the response header.
    """
    trace = RequestTrace(trace_id=str(uuid4()))
    response.headers["X-Trace-ID"] = trace.trace_id
    return trace


def record_mixed_trace(*, trace_store: TraceStore, trace: RequestTrace) -> None:
    """Persist one completed Mixed request trace snapshot.

    Args:
        trace_store: Shared request trace store.
        trace: Completed request trace.
    """
    trace_store.record(snapshot=trace.snapshot())


def checked_traced_query_filter[FilterT: BaseFilter](
    *,
    request: Request,
    filters: FilterT,
    trace_store: TraceStore,
    trace: RequestTrace,
) -> FilterT:
    """Validate query multimap parameters and record a 422 trace on validation failure.

    Args:
        request: Incoming HTTP request retaining raw query parameters.
        filters: Bound BaseFilter query instance.
        trace_store: Shared request trace store.
        trace: Current request trace.
    Return:
        Validated filter instance.
    """
    try:
        result = checked_query_filter(request=request, filters=filters)
    except RequestValidationError:
        trace.finish(
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            inner_dto=None,
            public_response=None,
        )
        record_mixed_trace(trace_store=trace_store, trace=trace)
        raise
    return result


def record_mixed_failure_outcomes(
    *,
    trace: RequestTrace,
    failure: MixedDependencyFailureSetDto,
) -> None:
    """Mark source rejections and unknown Forge outcomes in the request trace.

    Args:
        trace: Request trace containing upstream exchanges.
        failure: Typed dependency failure set returned by the composition.
    """
    for item in failure.failures:
        details = item.to_dict()
        outcome = (
            UpstreamOutcome.UNKNOWN
            if details["kind"] is MixedDependencyFailureTagEnum.FORGE_SOURCE
            and details["status_code"] == status.HTTP_202_ACCEPTED
            else UpstreamOutcome.FAILED
        )
        trace.record_upstream_outcome(
            service_name=details["backend"].value,
            outcome=outcome,
            error=f"Mixed dependency returned {details['kind'].value}",
        )


def build_mixed_failure_response(
    *,
    trace_store: TraceStore,
    failure: MixedDependencyFailureSetDto,
    response: Response,
    trace: RequestTrace,
    stage_started: float,
) -> MixedDependencyFailureResponse:
    """Validate, trace, and return a standard Mixed dependency failure response.

    Args:
        trace_store: Shared request trace store.
        failure: Typed dependency failure set.
        response: Outgoing HTTP response retaining dependency precedence status.
        trace: Current request trace.
        stage_started: Monotonic start of the composition stage.
    Return:
        Validated public failure response.
    """
    public_response = MixedDependencyFailureResponse.model_validate(failure.to_dict())
    record_mixed_failure_outcomes(trace=trace, failure=failure)
    trace.record_stage(name="BFF compose", started=stage_started, status="failed")
    response.status_code = failure.status_code
    response.headers["X-Trace-ID"] = trace.trace_id
    public_json = model_to_json_value(model=public_response)
    trace.finish(status=failure.status_code, inner_dto=public_json, public_response=public_json)
    record_mixed_trace(trace_store=trace_store, trace=trace)
    return public_response


def build_mixed_timeout_response(
    *,
    trace_store: TraceStore,
    response: Response,
    trace: RequestTrace,
    stage_started: float,
) -> MixedDependencyFailureResponse:
    """Build and record the Gateway-owned overall request deadline response.

    Args:
        trace_store: Shared request trace store.
        response: HTTP response whose status becomes 504.
        trace: Request trace after child cancellation and join completed.
        stage_started: Monotonic start of the composition stage.
    Return:
        Sanitized Gateway timeout response without a backend attribution.
    """
    failure = dependency_failure_set(errors=(gateway_deadline_failure(),))
    result = build_mixed_failure_response(
        trace_store=trace_store,
        failure=failure,
        response=response,
        trace=trace,
        stage_started=stage_started,
    )
    return result
