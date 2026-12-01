"""Shared typed failure mapping for Mixed request-owned fanout."""

import asyncio
from collections.abc import Callable, Coroutine, Sequence

from fastapi import status
from pydantic import TypeAdapter

from app.forge.application.inner_dto.forge_envelope_dto import (
    ForgeCommandFailureEnvelopeDto,
    ForgeCommandOutcomeDto,
    ForgeCommandSuccessEnvelopeDto,
)
from app.mixed_module.application.inner_dto.mixed_dependency_failure_inner_dto import (
    ForgeGatewayFailureDto,
    ForgeSourceFailureDto,
    MixedDependencyFailureDto,
    MixedDependencyFailureSetDto,
    MixedGatewayTimeoutFailureDto,
    OrchestrationGatewayFailureDto,
    OrchestrationSourceFailureDto,
)
from app.mixed_module.exceptions.mixed_exceptions import MixedDependencyFailureError
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.shared.exception import ForgeExcept, OrchestrationExcept
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind


def require_forge_success[ResultDictT](
    outcome: ForgeCommandOutcomeDto[ResultDictT],
) -> ForgeCommandSuccessEnvelopeDto[ResultDictT]:
    """Return a Forge success envelope or raise its exact source rejection.

    Args:
        outcome: Status-aware Forge command result.
    Return:
        Typed success envelope with the original request identity.
    """
    response = outcome.response
    if isinstance(response, ForgeCommandFailureEnvelopeDto):
        failure = ForgeSourceFailureDto(
            status_code=outcome.status_code,
            response=response,
        )
        raise MixedDependencyFailureError(failure=failure)
    result = response
    return result


def require_orchestration_success[ResultDictT](
    outcome: OrchestrationOutcomeDto[ResultDictT],
    result_adapter: TypeAdapter[ResultDictT],
) -> ResultDictT:
    """Return a typed Orchestration result or raise its original error body.

    Args:
        outcome: Status-aware Orchestration result.
        result_adapter: Operation-specific closed TypedDict validator.
    Return:
        Operation result dictionary validated at the adapter boundary.
    """
    response = outcome.response
    if outcome.body_kind is UpstreamReplyKind.ERROR:
        backend_error = OrchestrationBackendErrorResponse.model_validate(response)
        failure = OrchestrationSourceFailureDto(
            status_code=outcome.status_code,
            response=backend_error.to_inner_dto(),
        )
        raise MixedDependencyFailureError(failure=failure)
    result = result_adapter.validate_python(response, strict=True)
    return result


def forge_gateway_failure(error: ForgeExcept) -> MixedDependencyFailureError:
    """Preserve the original Forge exception status and request identity.

    Args:
        error: Typed Forge transport or response-boundary exception.
    Return:
        Mixed failure that triggers sibling cancellation.
    """
    response = error.to_forge_error_response()
    failure = ForgeGatewayFailureDto(
        status_code=error.status_code,
        code=response.code,
        message=response.message,
        retryable=response.retryable,
        request_id=response.request_id,
    )
    result = MixedDependencyFailureError(failure=failure)
    return result


def orchestration_gateway_failure(
    error: OrchestrationExcept,
) -> MixedDependencyFailureError:
    """Preserve the original Orchestration exception and Workspace identity.

    Args:
        error: Typed Orchestration transport or response-boundary exception.
    Return:
        Mixed failure that triggers sibling cancellation.
    """
    response = error.to_orchestration_error_response()
    failure = OrchestrationGatewayFailureDto(
        status_code=error.status_code,
        code=response.code,
        message=response.message,
        retryable=response.retryable,
        workspace_id=response.workspace_id,
    )
    result = MixedDependencyFailureError(failure=failure)
    return result


def gateway_deadline_failure() -> MixedDependencyFailureError:
    """Create a Gateway-owned deadline failure without backend attribution.

    Args:
        None.
    Return:
        Typed 504 failure for the complete Mixed request deadline.
    """
    failure = MixedGatewayTimeoutFailureDto(
        status_code=status.HTTP_504_GATEWAY_TIMEOUT,
        code="mixed_request_timeout",
        message="Mixed backend reads exceeded the Gateway request deadline",
        retryable=True,
    )
    result = MixedDependencyFailureError(failure=failure)
    return result


def dependency_failure_set(
    errors: tuple[MixedDependencyFailureError, ...],
) -> MixedDependencyFailureSetDto:
    """Collect typed child failures in backend order after TaskGroup joins.

    Args:
        errors: Caught typed child errors from the completed TaskGroup.
    Return:
        Typed error response. Forge status takes precedence if both legs fail.
    """
    failures: tuple[MixedDependencyFailureDto, ...] = tuple(
        sorted(
            (error.failure for error in errors),
            key=lambda failure: failure.to_dict()["backend"].value,
        )
    )
    result = MixedDependencyFailureSetDto(
        status_code=failures[0].status_code,
        failures=failures,
    )
    return result


def dependency_errors(
    errors: ExceptionGroup[MixedDependencyFailureError],
) -> tuple[MixedDependencyFailureError, ...]:
    """Flatten matching TaskGroup failures while preserving unexpected groups.

    Args:
        errors: ExceptionGroup selected by ``except* MixedDependencyFailureError``.
    Return:
        Flat typed failures after TaskGroup cancellation and join.
    """
    result: list[MixedDependencyFailureError] = []
    for error in errors.exceptions:
        if isinstance(error, MixedDependencyFailureError):
            result.append(error)
        else:
            result.extend(dependency_errors(errors=error))
    return tuple(result)


def completed_task_result[ResultT](task: asyncio.Task[ResultT] | None) -> ResultT:
    """Read one result after its owning TaskGroup has completed successfully.

    Args:
        task: Task handle captured inside the owning TaskGroup.
    Return:
        The completed task result.
    """
    if task is None:
        raise RuntimeError("TaskGroup completed without creating a result task")
    result = task.result()
    return result


async def run_mixed_task_group[ResultT](
    *,
    populate: Callable[[asyncio.TaskGroup], Callable[[], ResultT]],
) -> ResultT | MixedDependencyFailureSetDto:
    """Execute a TaskGroup fanout and capture typed Mixed dependency failures.

    Args:
        populate: Callback registering child tasks on the group and returning a result reader.
    Return:
        Completed fanout result, or a combined dependency failure set.
    """
    read_result: Callable[[], ResultT] | None = None
    failure_result: MixedDependencyFailureSetDto | None = None
    try:
        async with asyncio.TaskGroup() as task_group:
            read_result = populate(task_group)
    except* MixedDependencyFailureError as errors:
        failure_result = dependency_failure_set(errors=dependency_errors(errors=errors))
    if failure_result is not None:
        return failure_result
    if read_result is None:
        raise RuntimeError("TaskGroup completed without registering a result reader")
    result = read_result()
    return result


async def run_mixed_fanout_pair[LeftT, RightT](
    *,
    left: Coroutine[None, None, LeftT],
    right: Coroutine[None, None, RightT],
) -> tuple[LeftT, RightT] | MixedDependencyFailureSetDto:
    """Execute two heterogeneous dependency calls concurrently inside one TaskGroup.

    Args:
        left: First dependency coroutine to schedule concurrently.
        right: Second dependency coroutine to schedule concurrently.
    Return:
        Pair of resolved dependency results, or a combined dependency failure set.
    """

    def _populate(task_group: asyncio.TaskGroup) -> Callable[[], tuple[LeftT, RightT]]:
        left_task = task_group.create_task(left)
        right_task = task_group.create_task(right)
        return lambda: (left_task.result(), right_task.result())

    result = await run_mixed_task_group(populate=_populate)
    return result


async def run_mixed_task_list[ItemT](
    *,
    tasks: Sequence[Coroutine[None, None, ItemT]],
) -> tuple[ItemT, ...] | MixedDependencyFailureSetDto:
    """Execute homogeneous dependency calls concurrently inside one TaskGroup.

    Args:
        tasks: Sequence of dependency coroutines to schedule concurrently.
    Return:
        Ordered tuple of resolved dependency results, or a dependency failure set.
    """

    def _populate(task_group: asyncio.TaskGroup) -> Callable[[], tuple[ItemT, ...]]:
        started = [task_group.create_task(task) for task in tasks]
        return lambda: tuple(item.result() for item in started)

    result = await run_mixed_task_group(populate=_populate)
    return result
