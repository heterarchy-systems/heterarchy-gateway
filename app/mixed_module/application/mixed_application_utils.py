"""Shared typed failure mapping for Mixed compositions."""

from fastapi import status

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
)
from app.mixed_module.exceptions.mixed_exceptions import MixedDependencyFailureError
from app.shared.exception import ForgeExcept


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


def gateway_deadline_failure() -> MixedDependencyFailureError:
    """Create a Gateway-owned deadline failure without backend attribution.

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
    """Collect typed dependency failures in backend order.

    Args:
        errors: Caught typed dependency errors.
    Return:
        Typed error response carrying the first failure's status.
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
