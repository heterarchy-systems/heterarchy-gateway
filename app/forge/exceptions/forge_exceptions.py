"""Typed Forge command failure envelopes."""

from typing import Annotated

from fastapi import status
from pydantic import Field

from app.forge.application.inner_dto.forge_envelope_dto import (
    ForgeCommandFailureEnvelopeDto,
    ForgeWireErrorDto,
)
from app.forge.schema.types.forge_types import (
    ForgeApiVersion,
    ForgeErrorCode,
    ForgeFailureFlag,
    ForgeUUID,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.exception.forge_exception import ForgeErrorResponse
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeErrorCodeEnum,
)
from app.shared.types.http_types import (
    ResponseModelDefinition,
    ResponseModels,
    build_response_models,
)


class ForgeWireError(StrictSchemaModel):
    """Complete sanitized Forge failure details from the Source envelope."""

    code: Annotated[ForgeErrorCode, Field(description="Stable Source error code.")]
    message: Annotated[str, Field(description="Stable sanitized Source message.")]
    category: Annotated[str, Field(description="Source error category.")]
    retryable: Annotated[bool, Field(description="Source retry safety claim.")]
    recovery_action: Annotated[str, Field(description="Source recovery action.")]
    recovery_hint: Annotated[str, Field(description="Source recovery guidance, possibly empty.")]
    readback: Annotated[
        None,
        Field(
            description=(
                "Source readback key; only null is accepted. Forge attaches one on UNKNOWN_OUTCOME "
                "(202) for workspace.register (kind workspace_registration) and location.remove "
                "(kind location_removal), which the Gateway answers with 502 forge_invalid_payload."
            )
        ),
    ]

    def to_inner_dto(self) -> ForgeWireErrorDto:
        """Build an immutable typed Forge error DTO.

        Args:
            None.
        Return:
            Typed Forge failure details.
        """
        result = ForgeWireErrorDto(
            code=ForgeErrorCodeEnum(self.code),
            message=self.message,
            category=self.category,
            retryable=self.retryable,
            recovery_action=self.recovery_action,
            recovery_hint=self.recovery_hint,
            readback=self.readback,
        )
        return result


class ForgeFailureEnvelope(StrictSchemaModel):
    """Versioned Forge failure response, including its original identity."""

    forge_api: Annotated[ForgeApiVersion, Field(description="Forge command API version.")]
    request_id: Annotated[ForgeUUID, Field(description="Request identity echoed by Forge.")]
    ok: Annotated[ForgeFailureFlag, Field(description="Forge command failed.")]
    error: Annotated[ForgeWireError, Field(description="Sanitized Forge failure details.")]

    def to_inner_dto(self) -> ForgeCommandFailureEnvelopeDto:
        """Build an immutable failure envelope DTO without rewriting identity.

        Args:
            None.
        Return:
            Typed Forge failure envelope.
        """
        result = ForgeCommandFailureEnvelopeDto(
            forge_api=self.forge_api,
            request_id=self.request_id,
            error=self.error.to_inner_dto(),
        )
        return result


FORGE_ERROR_RESPONSES: ResponseModels = build_response_models(
    definitions=(
        ResponseModelDefinition(
            status_code=status.HTTP_202_ACCEPTED,
            model=ForgeFailureEnvelope,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_400_BAD_REQUEST,
            model=ForgeFailureEnvelope,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_409_CONFLICT,
            model=ForgeFailureEnvelope,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_502_BAD_GATEWAY,
            model=ForgeErrorResponse,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            model=ForgeErrorResponse,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            model=ForgeFailureEnvelope,
        ),
    )
)
