"""Typed request mapping and Source envelope validation for Forge commands."""

from collections.abc import Callable, Mapping
from uuid import UUID

from fastapi import status
from pydantic import JsonValue, ValidationError

from app.forge.application.inner_dto.forge_envelope_dto import (
    ForgeCommandEnvelopeDto,
    ForgeCommandOutcomeDto,
    ForgeCommandSuccessEnvelopeDto,
)
from app.forge.exceptions.forge_exceptions import (
    ForgeFailureEnvelope,
)
from app.forge.schema.envelope.forge_envelope_schema import (
    ForgeCommandRequest,
    ForgeSuccessEnvelope,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.base_schema import StrictSchemaModel
from app.shared.exception import ForgeExcept
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeErrorCodeEnum,
)
from app.shared.types.upstream_exchange import UpstreamJsonExchange

_PRE_ENVELOPE_REJECTIONS: dict[int, tuple[ForgeErrorCodeEnum, ...]] = {
    status.HTTP_400_BAD_REQUEST: (
        ForgeErrorCodeEnum.AUTH_FAILED,
        ForgeErrorCodeEnum.INVALID_INPUT,
    ),
    status.HTTP_503_SERVICE_UNAVAILABLE: (ForgeErrorCodeEnum.CAPACITY_EXCEEDED,),
}
_SOURCE_FAILURE_STATUSES = (
    status.HTTP_202_ACCEPTED,
    status.HTTP_400_BAD_REQUEST,
    status.HTTP_409_CONFLICT,
    status.HTTP_503_SERVICE_UNAVAILABLE,
)


async def execute_forge_operation[
    PayloadSchema: StrictSchemaModel,
    PayloadValueT,
    ResultDictT,
](
    *,
    calling: ForgeCalling,
    request: ForgeCommandRequest[PayloadSchema],
    operation: ForgeCommandOpEnum,
    payload: Mapping[str, PayloadValueT],
    parse_result: Callable[[JsonValue], ResultDictT],
) -> ForgeCommandOutcomeDto[ResultDictT]:
    """Validate the command operation discriminator and execute one Forge operation.

    Args:
        calling: Request-scoped Forge HTTP caller.
        request: Validated versioned Forge command envelope.
        operation: Operation fixed by the selected route.
        payload: Closed TypedDict operation payload.
        parse_result: Source result parser returning an immutable DTO TypedDict.
    Return:
        Immutable typed Source response preserving its original HTTP status.
    """
    if ForgeCommandOpEnum(request.op) is not operation:
        raise ValueError("Forge command operation does not match its route")
    envelope = request.to_inner_dto(payload=payload)
    exchange = await calling.call_command(
        op=envelope.op,
        request_id=envelope.request_id,
        envelope=envelope.to_dict(),
    )
    result = validate_command_exchange(
        exchange=exchange, envelope=envelope, parse_result=parse_result
    )
    if result.status_code == status.HTTP_202_ACCEPTED:
        calling.record_unknown_outcome()
    return result


def validate_command_exchange[ResultDictT](
    exchange: UpstreamJsonExchange,
    envelope: ForgeCommandEnvelopeDto,
    parse_result: Callable[[JsonValue], ResultDictT],
) -> ForgeCommandOutcomeDto[ResultDictT]:
    """Validate Source status, common envelope, identity, and operation result.

    Args:
        exchange: Decoded JSON value and HTTP status from the bounded caller.
        envelope: Original caller-supplied command identity.
        parse_result: Operation parser returning its concrete result TypedDict.
    Return:
        Typed Source response DTO preserving its original HTTP status.
    """
    request_id = envelope.request_id
    if exchange.status_code == status.HTTP_200_OK:
        result = _validate_success(
            payload=exchange.payload, request_id=request_id, parse_result=parse_result
        )
    else:
        failure = _validate_failure(
            status_code=exchange.status_code, payload=exchange.payload, request_id=request_id
        )
        result = ForgeCommandOutcomeDto(
            status_code=exchange.status_code,
            response=failure.to_inner_dto(),
        )
    return result


def _validate_success[ResultDictT](
    payload: JsonValue,
    request_id: UUID,
    parse_result: Callable[[JsonValue], ResultDictT],
) -> ForgeCommandOutcomeDto[ResultDictT]:
    try:
        response = ForgeSuccessEnvelope[JsonValue].model_validate(payload)
    except (ValidationError, ValueError) as error:
        raise _invalid_forge_exchange(request_id=request_id) from error
    if response.request_id != request_id:
        raise _invalid_forge_exchange(request_id=request_id)
    try:
        result_dict = parse_result(response.result)
    except (ValidationError, ValueError) as error:
        raise _invalid_forge_exchange(request_id=request_id) from error
    success = ForgeCommandSuccessEnvelopeDto[ResultDictT](
        forge_api=response.forge_api,
        request_id=response.request_id,
        result=result_dict,
    )
    result: ForgeCommandOutcomeDto[ResultDictT] = ForgeCommandOutcomeDto(
        status_code=status.HTTP_200_OK,
        response=success,
    )
    return result


def _validate_failure(
    status_code: int,
    payload: JsonValue,
    request_id: UUID,
) -> ForgeFailureEnvelope:
    if status_code not in _SOURCE_FAILURE_STATUSES:
        raise _invalid_forge_exchange(request_id=request_id)
    try:
        response = ForgeFailureEnvelope.model_validate(payload)
    except (ValidationError, ValueError) as error:
        raise _invalid_forge_exchange(request_id=request_id) from error

    error_code = ForgeErrorCodeEnum(response.error.code)
    response_request_id = response.request_id
    if response_request_id != request_id and not _is_pre_envelope_rejection(
        status_code=status_code,
        error_code=error_code,
        request_id=response_request_id,
    ):
        raise _invalid_forge_exchange(request_id=request_id)
    if (
        status_code == status.HTTP_202_ACCEPTED
        and error_code is not ForgeErrorCodeEnum.UNKNOWN_OUTCOME
    ):
        raise _invalid_forge_exchange(request_id=request_id)
    if error_code is ForgeErrorCodeEnum.UNKNOWN_OUTCOME and status_code != status.HTTP_202_ACCEPTED:
        raise _invalid_forge_exchange(request_id=request_id)
    return response


def _is_pre_envelope_rejection(
    status_code: int,
    error_code: ForgeErrorCodeEnum,
    request_id: UUID,
) -> bool:
    allowed_codes = _PRE_ENVELOPE_REJECTIONS.get(status_code, ())
    result = request_id.int == 0 and error_code in allowed_codes
    return result


def _invalid_forge_exchange(request_id: UUID) -> ForgeExcept:
    result = ForgeExcept(
        status_code=status.HTTP_502_BAD_GATEWAY,
        code="forge_invalid_payload",
        message="Upstream forge returned an invalid command envelope",
        retryable=False,
        request_id=request_id,
    )
    return result
