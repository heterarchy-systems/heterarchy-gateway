"""Immutable wire DTOs for common Forge command envelope values."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import JsonValue

from app.forge.application.inner_dto.types.forge_envelope_types import (
    ForgeCommandEnvelopeDict,
    ForgeCommandOutcomeDict,
    ForgeCommandResponseDict,
    ForgeFailureEnvelopeDict,
    ForgeReadbackDict,
    ForgeSuccessEnvelopeDict,
    ForgeWireErrorDict,
)
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeErrorCodeEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeWireErrorDto:
    """Immutable sanitized failure details from Forge."""

    code: ForgeErrorCodeEnum
    message: str
    category: str
    retryable: bool
    recovery_action: str
    recovery_hint: str
    readback: ForgeReadbackDict | None

    def to_dict(self) -> ForgeWireErrorDict:
        """Serialize the complete Forge error contract.

        Args:
            None.
        Return:
            Typed Forge error details.
        """
        result = ForgeWireErrorDict(
            code=self.code,
            message=self.message,
            category=self.category,
            retryable=self.retryable,
            recovery_action=self.recovery_action,
            recovery_hint=self.recovery_hint,
            readback=self.readback,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCommandEnvelopeDto:
    """Immutable versioned Forge request envelope."""

    forge_api: int
    request_id: UUID
    op: ForgeCommandOpEnum
    payload: JsonValue

    def to_dict(self) -> ForgeCommandEnvelopeDict:
        """Serialize a command envelope without regenerating its identity.

        Args:
            None.
        Return:
            Complete typed Forge request envelope.
        """
        result: ForgeCommandEnvelopeDict = ForgeCommandEnvelopeDict(
            forge_api=self.forge_api,
            request_id=str(self.request_id),
            op=self.op.value,
            payload=self.payload,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCommandSuccessEnvelopeDto[ResultDictT]:
    """Immutable success envelope around an operation-specific result DTO."""

    forge_api: int
    request_id: UUID
    result: ResultDictT

    def to_dict(self) -> ForgeSuccessEnvelopeDict[ResultDictT]:
        """Serialize the common successful Forge response envelope.

        Args:
            None.
        Return:
            Typed successful response envelope.
        """
        result: ForgeSuccessEnvelopeDict[ResultDictT] = ForgeSuccessEnvelopeDict(
            forge_api=self.forge_api,
            request_id=self.request_id,
            ok=True,
            result=self.result,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCommandFailureEnvelopeDto:
    """Immutable failure envelope preserving Source status and request identity."""

    forge_api: int
    request_id: UUID
    error: ForgeWireErrorDto

    def to_dict(self) -> ForgeFailureEnvelopeDict:
        """Serialize the common failed Forge response envelope.

        Args:
            None.
        Return:
            Typed failed response envelope.
        """
        result: ForgeFailureEnvelopeDict = ForgeFailureEnvelopeDict(
            forge_api=self.forge_api,
            request_id=self.request_id,
            ok=False,
            error=self.error.to_dict(),
        )
        return result


type ForgeCommandBodyDto[ResultDictT] = (
    ForgeCommandSuccessEnvelopeDto[ResultDictT] | ForgeCommandFailureEnvelopeDto
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCommandOutcomeDto[ResultDictT]:
    """Immutable HTTP status and typed Forge response envelope."""

    status_code: int
    response: ForgeCommandBodyDto[ResultDictT]

    def to_dict(self) -> ForgeCommandOutcomeDict[ResultDictT]:
        """Serialize the status and nested response envelope for the route.

        Args:
            None.
        Return:
            Typed status and JSON response payload.
        """
        if isinstance(self.response, ForgeCommandSuccessEnvelopeDto):
            response: ForgeCommandResponseDict[ResultDictT] = self.response.to_dict()
        else:
            response = self.response.to_dict()
        result: ForgeCommandOutcomeDict[ResultDictT] = ForgeCommandOutcomeDict(
            status_code=self.status_code,
            response=response,
        )
        return result
