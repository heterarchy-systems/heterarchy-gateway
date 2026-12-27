"""Typed Forge command failure envelopes."""

from typing import Annotated, Literal

from fastapi import status
from pydantic import Field

from app.forge.application.inner_dto.forge_envelope_dto import (
    ForgeCommandFailureEnvelopeDto,
    ForgeWireErrorDto,
)
from app.forge.application.inner_dto.types.forge_envelope_types import (
    ForgeLocationRemovalReadbackDict,
    ForgeWorkspaceRegistrationReadbackDict,
)
from app.forge.schema.types.forge_types import (
    ForgeApiVersion,
    ForgeErrorCode,
    ForgeFailureFlag,
    ForgeUUID,
    Int64,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.exception.forge_exception import ForgeErrorResponse
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeErrorCodeEnum,
    ForgeLocationRemovalModeKindEnum,
    ForgeReadbackKindEnum,
)
from app.shared.types.http_types import (
    ResponseModelDefinition,
    ResponseModels,
    build_response_models,
)


class ForgeLocationRemovalReadback(StrictSchemaModel):
    """Original identities of a location.remove whose outcome Forge could not confirm."""

    kind: Annotated[
        Literal[ForgeReadbackKindEnum.LOCATION_REMOVAL],
        Field(description="Readback hint discriminator."),
    ]
    location_id: Annotated[ForgeUUID, Field(description="Location that was to be removed.")]
    expected_revision: Annotated[Int64, Field(description="Location revision the command named.")]
    mode: Annotated[
        Literal[ForgeLocationRemovalModeKindEnum.LIST_ONLY],
        Field(description="Removal mode the command named."),
    ]
    expected_root_fingerprint: Annotated[None, Field(description="Always null in Forge.")]
    expected_state: Annotated[None, Field(description="Always null in Forge.")]

    def to_dict(self) -> ForgeLocationRemovalReadbackDict:
        """Serialize the hint into its closed wire dictionary.

        Args:
            None.
        Return:
            Closed location.remove readback dictionary.
        """
        result = ForgeLocationRemovalReadbackDict(
            kind=self.kind,
            location_id=self.location_id,
            expected_revision=self.expected_revision,
            mode=self.mode,
            expected_root_fingerprint=None,
            expected_state=None,
        )
        return result


class ForgeWorkspaceRegistrationReadback(StrictSchemaModel):
    """Original identities of a workspace.register whose outcome Forge could not confirm."""

    kind: Annotated[
        Literal[ForgeReadbackKindEnum.WORKSPACE_REGISTRATION],
        Field(description="Readback hint discriminator."),
    ]
    locator: Annotated[str, Field(description="Workspace locator the command named.")]
    proposed_workspace_id: Annotated[
        ForgeUUID, Field(description="Workspace identity the command proposed.")
    ]
    expected_root_fingerprint: Annotated[
        str, Field(description="Root fingerprint the command expected.")
    ]

    def to_dict(self) -> ForgeWorkspaceRegistrationReadbackDict:
        """Serialize the hint into its closed wire dictionary.

        Args:
            None.
        Return:
            Closed workspace.register readback dictionary.
        """
        result = ForgeWorkspaceRegistrationReadbackDict(
            kind=self.kind,
            locator=self.locator,
            proposed_workspace_id=self.proposed_workspace_id,
            expected_root_fingerprint=self.expected_root_fingerprint,
        )
        return result


class ForgeWireError(StrictSchemaModel):
    """Complete sanitized Forge failure details from the Source envelope."""

    code: Annotated[ForgeErrorCode, Field(description="Stable Source error code.")]
    message: Annotated[str, Field(description="Stable sanitized Source message.")]
    category: Annotated[str, Field(description="Source error category.")]
    retryable: Annotated[bool, Field(description="Source retry safety claim.")]
    recovery_action: Annotated[str, Field(description="Source recovery action.")]
    recovery_hint: Annotated[str, Field(description="Source recovery guidance, possibly empty.")]
    readback: Annotated[
        Annotated[
            ForgeLocationRemovalReadback | ForgeWorkspaceRegistrationReadback,
            Field(discriminator="kind"),
        ]
        | None,
        Field(
            description=(
                "Identities to read back on UNKNOWN_OUTCOME (202): sent for workspace.register "
                "and location.remove, null for every other command."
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
            readback=self.readback.to_dict() if self.readback is not None else None,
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
