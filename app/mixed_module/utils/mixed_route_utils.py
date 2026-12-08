"""Trace, cancellation, and HTTP response handling for Mixed routes."""

import asyncio
from time import perf_counter
from uuid import UUID, uuid4

from fastapi import HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError

from app.mixed_module.application.inner_dto.mixed_dag_run_overview_inner_dto import (
    MixedDagRunOverviewInnerDto,
)
from app.mixed_module.application.inner_dto.mixed_dependency_failure_inner_dto import (
    MixedDependencyFailureSetDto,
)
from app.mixed_module.application.mixed_application_utils import (
    dependency_failure_set,
    gateway_deadline_failure,
)
from app.mixed_module.application.mixed_dag_governance_app import (
    MixedDagGovernanceApplication,
)
from app.mixed_module.application.mixed_dag_run_dispatch_app import MixedDagRunDispatchApplication
from app.mixed_module.application.mixed_dag_run_overview_app import (
    MixedDagRunOverviewApplication,
)
from app.mixed_module.exceptions.mixed_exceptions import (
    MixedDependencyFailureError,
    MixedDependencyFailureResponse,
    MixedRequestContextError,
)
from app.mixed_module.schema.mixed_dag_governance_schema import (
    MixedDagGovernanceRequest,
    MixedDagGovernanceResponse,
)
from app.mixed_module.schema.mixed_dag_run_dispatch_schema import ForgeDispatchDagRunTurnRequest
from app.mixed_module.schema.mixed_dag_run_overview_schema import (
    MixedDagRunOverviewResponse,
)
from app.mixed_module.schema.types.mixed_types import MixedRequestValidationIssue
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_turn_schema import (
    DispatchDagRunTurnResponse,
)
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.base_filter import BaseFilter
from app.shared.filter_module.mixed_module_filter import MixedDagRunOverviewFilter
from app.shared.ingredient_element.gateway.mixed_enums import MixedDependencyFailureTagEnum
from app.shared.ingredient_element.gateway.request_trace_enums import (
    FailureScenario,
    UpstreamOutcome,
)
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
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
    Return:
        None.
    """
    trace_store.record(snapshot=trace.snapshot())


def enforce_failure_simulation_enabled(
    *,
    runtime_settings: GatewayRuntimeSettings,
    trace_store: TraceStore,
    failure_scenario: FailureScenario | None,
    trace: RequestTrace,
) -> None:
    """Reject disabled failure injection before opening upstream calls.

    Args:
        runtime_settings: Configured runtime settings gating failure simulation.
        trace_store: Shared request trace store.
        failure_scenario: Optional development failure scenario.
        trace: Request trace finished when simulation is disabled.
    Return:
        None when the request may proceed.
    """
    if failure_scenario is not None and not runtime_settings.failure_simulation_enabled:
        trace.finish(status=status.HTTP_403_FORBIDDEN, inner_dto=None, public_response=None)
        record_mixed_trace(trace_store=trace_store, trace=trace)
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="Failure simulation is disabled",
            headers={"X-Trace-ID": trace.trace_id},
        )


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
    Return:
        None.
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


class MixedRouteExecutor:
    """Own request tracing, deadline, and response handling for Mixed reads."""

    def __init__(
        self,
        forge_calling: ForgeCalling,
        orchestration_calling: OrchestrationCalling,
        runtime_settings: GatewayRuntimeSettings,
        trace_store: TraceStore,
    ) -> None:
        """Bind the request-specific callers and runtime policies.

        Args:
            forge_calling: Caller carrying the Forge authorization header.
            orchestration_calling: Caller carrying the Orchestration header.
            runtime_settings: Timeout and development simulation policy.
            trace_store: Bounded request trace store.
        Return:
            None.
        """
        self._forge_calling = forge_calling
        self._orchestration_calling = orchestration_calling
        self._runtime_settings = runtime_settings
        self._trace_store = trace_store

    @staticmethod
    def _request_validation_issue(error: MixedRequestContextError) -> RequestValidationError:
        """Convert a path/body identity mismatch into FastAPI's standard 422 body.

        Args:
            error: Typed preflight rejection raised before upstream fanout.
        Return:
            FastAPI validation error retaining the rejected request location.
        """
        issue = MixedRequestValidationIssue(
            type="value_error",
            loc=error.location,
            msg=error.message,
            input=error.rejected_value,
        )
        result = RequestValidationError([issue])
        return result

    async def execute_dag_run_overview(
        self,
        request: Request,
        response: Response,
        workspace_id: UUID,
        dag_run_id: UUID,
        filters: MixedDagRunOverviewFilter,
        failure_scenario: FailureScenario | None,
    ) -> MixedDagRunOverviewResponse | MixedDependencyFailureResponse:
        """Execute the filtered Mixed DAG-run overview request.

        Args:
            request: Incoming request retaining the original query multimap.
            response: HTTP response for trace and upstream source status.
            workspace_id: Workspace identity selected by the route path.
            dag_run_id: DAG-run identity selected by the route path.
            filters: Required Forge caller context and optional observations.
            failure_scenario: Optional development failure injection.
        Return:
            Validated overview or preserved dependency failure response.
        """
        trace = start_mixed_trace(response=response)
        enforce_failure_simulation_enabled(
            runtime_settings=self._runtime_settings,
            trace_store=self._trace_store,
            failure_scenario=failure_scenario,
            trace=trace,
        )
        checked_filters = checked_traced_query_filter(
            request=request,
            filters=filters,
            trace_store=self._trace_store,
            trace=trace,
        )
        application = MixedDagRunOverviewApplication(
            forge_calling=self._forge_calling.with_trace(
                trace=trace, failure_scenario=failure_scenario
            ),
            orchestration_calling=self._orchestration_calling.with_trace(
                trace=trace, failure_scenario=failure_scenario
            ),
        )
        stage_started = perf_counter()
        try:
            async with asyncio.timeout(self._runtime_settings.http_timeout_seconds):
                outcome = await application.execute(
                    workspace_id=workspace_id, dag_run_id=dag_run_id, filters=checked_filters
                )
        except TimeoutError:
            result = build_mixed_timeout_response(
                trace_store=self._trace_store,
                response=response,
                trace=trace,
                stage_started=stage_started,
            )
            return result
        match outcome:
            case MixedDependencyFailureSetDto():
                result = build_mixed_failure_response(
                    trace_store=self._trace_store,
                    failure=outcome,
                    response=response,
                    trace=trace,
                    stage_started=stage_started,
                )
                return result
            case MixedDagRunOverviewInnerDto() if not outcome.matches_filter:
                public_response = MixedDagRunOverviewResponse.model_validate(outcome.to_dict())
                inner_json = model_to_json_value(model=public_response)
                trace.record_stage(name="BFF compose", started=stage_started, status="success")
                trace.finish(
                    status=status.HTTP_404_NOT_FOUND, inner_dto=inner_json, public_response=None
                )
                record_mixed_trace(trace_store=self._trace_store, trace=trace)
                raise HTTPException(
                    status.HTTP_404_NOT_FOUND,
                    detail="No DAG-run overview matches the requested observations",
                    headers={"X-Trace-ID": trace.trace_id},
                )
            case MixedDagRunOverviewInnerDto():
                result = MixedDagRunOverviewResponse.model_validate(outcome.to_dict())
                trace.record_stage(name="BFF compose", started=stage_started, status="success")
                public_json = model_to_json_value(model=result)
                trace.finish(
                    status=status.HTTP_200_OK, inner_dto=public_json, public_response=public_json
                )
                record_mixed_trace(trace_store=self._trace_store, trace=trace)
                return result

    async def execute_dag_governance(
        self,
        response: Response,
        workspace_id: UUID,
        request: MixedDagGovernanceRequest,
        failure_scenario: FailureScenario | None,
    ) -> MixedDagGovernanceResponse | MixedDependencyFailureResponse:
        """Execute the Mixed independent DAG and governance read request.

        Args:
            response: HTTP response for trace and upstream source status.
            workspace_id: Workspace identity selected by the route path.
            request: Caller-owned Forge context and governance key.
            failure_scenario: Optional development failure injection.
        Return:
            Validated governance view or preserved dependency failures.
        """
        trace = start_mixed_trace(response=response)
        enforce_failure_simulation_enabled(
            runtime_settings=self._runtime_settings,
            trace_store=self._trace_store,
            failure_scenario=failure_scenario,
            trace=trace,
        )
        application = MixedDagGovernanceApplication(
            forge_calling=self._forge_calling.with_trace(
                trace=trace, failure_scenario=failure_scenario
            ),
            orchestration_calling=self._orchestration_calling.with_trace(
                trace=trace, failure_scenario=failure_scenario
            ),
        )
        stage_started = perf_counter()
        try:
            async with asyncio.timeout(self._runtime_settings.http_timeout_seconds):
                outcome = await application.execute(workspace_id=workspace_id, request=request)
        except MixedRequestContextError as error:
            validation_error = self._request_validation_issue(error=error)
            trace.record_stage(
                name="BFF request", started=stage_started, status="failed", error=error.message
            )
            trace.finish(
                status=status.HTTP_422_UNPROCESSABLE_CONTENT, inner_dto=None, public_response=None
            )
            record_mixed_trace(trace_store=self._trace_store, trace=trace)
            raise validation_error from error
        except TimeoutError:
            result = build_mixed_timeout_response(
                trace_store=self._trace_store,
                response=response,
                trace=trace,
                stage_started=stage_started,
            )
            return result
        match outcome:
            case MixedDependencyFailureSetDto():
                result = build_mixed_failure_response(
                    trace_store=self._trace_store,
                    failure=outcome,
                    response=response,
                    trace=trace,
                    stage_started=stage_started,
                )
                return result
            case _:
                result = MixedDagGovernanceResponse.model_validate(outcome.to_dict())
                trace.record_stage(name="BFF compose", started=stage_started, status="success")
                public_json = model_to_json_value(model=result)
                trace.finish(
                    status=status.HTTP_200_OK, inner_dto=public_json, public_response=public_json
                )
                record_mixed_trace(trace_store=self._trace_store, trace=trace)
                return result


async def execute_forge_dispatch(
    *,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    runtime_settings: GatewayRuntimeSettings,
    response: Response,
    workspace_id: UUID,
    dag_run_id: UUID,
    member_id: UUID,
    payload: ForgeDispatchDagRunTurnRequest,
) -> (
    DispatchDagRunTurnResponse | OrchestrationBackendErrorResponse | MixedDependencyFailureResponse
):
    """Resolve the current Forge lease and execute one typed Orchestration dispatch turn.

    Args:
        forge_calling: Request-scoped Forge upstream caller.
        orchestration_calling: Request-scoped Orchestration upstream caller.
        runtime_settings: Configured timeout policy.
        response: HTTP response retaining upstream status codes.
        workspace_id: Workspace identity selected by the route path.
        dag_run_id: DAG-run identity selected by the route path.
        member_id: DAG-run member identity selected by the route path.
        payload: Dispatch request carrying scope, lease fence, and snapshot identity.
    Return:
        Validated dispatch response, Orchestration error envelope, or Mixed dependency failure.
    """
    try:
        outcome = await MixedDagRunDispatchApplication(
            forge_calling=forge_calling,
            orchestration_calling=orchestration_calling,
        ).dispatch_turn(
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            member_id=member_id,
            request=payload,
            timeout_floor_seconds=runtime_settings.http_timeout_seconds,
        )
    except MixedDependencyFailureError as error:
        failure = dependency_failure_set(errors=(error,))
        response.status_code = failure.status_code
        failed = MixedDependencyFailureResponse.model_validate(failure.to_dict())
        return failed
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DispatchDagRunTurnResponse,
        workspace_id=workspace_id,
    )
    return result
