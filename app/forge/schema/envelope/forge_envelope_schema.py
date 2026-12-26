"""Strict common request and success envelope schemas for Forge commands."""

from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import Field

from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandEnvelopeDto
from app.forge.schema.types.forge_types import (
    ForgeApiVersion,
    ForgeCommandOp,
    ForgeSuccessFlag,
    ForgeUUID,
    Int64,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgePrincipalKindEnum,
)
from app.shared.types.json_contract import validate_json_object


class ForgeLocator(StrictSchemaModel):
    """Validated locator fields shared by Forge workspace operations."""

    location_id: Annotated[ForgeUUID, Field(description="Forge Location identity.")]
    expected_revision: Annotated[
        Int64,
        Field(description="Observed Location revision used to resolve the locator."),
    ]
    relative_root: Annotated[
        str,
        Field(description="Relative workspace root resolved beneath the Location."),
    ]


class ForgeWorkspaceScope(StrictSchemaModel):
    """Resolved Workspace revision and its Source Location locator."""

    workspace_id: Annotated[ForgeUUID, Field(description="Forge Workspace identity.")]
    workspace_revision: Annotated[
        Int64,
        Field(description="Observed Workspace revision."),
    ]
    locator: Annotated[ForgeLocator, Field(description="Source Location locator.")]


class ForgeTrustedStdioPrincipal(StrictSchemaModel):
    """Trusted local stdio principal identity without token or grant identifiers."""

    kind: Annotated[
        Literal[ForgePrincipalKindEnum.TRUSTED_STDIO],
        Field(description="Trusted stdio principal kind discriminator."),
    ]


class ForgeDirectTokenPrincipal(StrictSchemaModel):
    """Direct token principal identity carrying only token_id."""

    kind: Annotated[
        Literal[ForgePrincipalKindEnum.DIRECT_TOKEN],
        Field(description="Direct token principal kind discriminator."),
    ]
    token_id: Annotated[
        ForgeUUID,
        Field(description="Direct token identity."),
    ]


class ForgeOAuthGrantPrincipal(StrictSchemaModel):
    """OAuth grant principal identity carrying only grant_id."""

    kind: Annotated[
        Literal[ForgePrincipalKindEnum.OAUTH_GRANT],
        Field(description="OAuth grant principal kind discriminator."),
    ]
    grant_id: Annotated[
        ForgeUUID,
        Field(description="OAuth grant identity."),
    ]


type ForgePrincipal = Annotated[
    ForgeTrustedStdioPrincipal | ForgeDirectTokenPrincipal | ForgeOAuthGrantPrincipal,
    Field(discriminator="kind"),
]


class ForgeSessionActor(StrictSchemaModel):
    """Caller session and principal identity bound to a Workspace."""

    session_id: Annotated[ForgeUUID, Field(description="Forge Agent session identity.")]
    principal: Annotated[ForgePrincipal, Field(description="Authenticated principal identity.")]
    workspace_id: Annotated[ForgeUUID, Field(description="Workspace identity bound to the actor.")]


class ForgeCommandRequest[PayloadSchema: StrictSchemaModel](StrictSchemaModel):
    """Versioned public request envelope for a single Forge command route."""

    forge_api: Annotated[ForgeApiVersion, Field(description="Forge command API version.")]
    request_id: Annotated[ForgeUUID, Field(description="Caller-supplied Forge command identity.")]
    op: Annotated[
        ForgeCommandOp,
        Field(description="Forge command operation selected by this route."),
    ]
    payload: Annotated[PayloadSchema, Field(description="Strict operation payload.")]

    def to_inner_dto[PayloadValueT](
        self, payload: Mapping[str, PayloadValueT]
    ) -> ForgeCommandEnvelopeDto:
        """Build the immutable versioned command envelope for the caller.

        Args:
            payload: Operation payload returned by its closed typed DTO.
        Return:
            Immutable Forge command envelope DTO.
        """
        payload_value = validate_json_object(value=payload)
        result = ForgeCommandEnvelopeDto(
            forge_api=self.forge_api,
            request_id=self.request_id,
            op=ForgeCommandOpEnum(self.op),
            payload=payload_value,
        )
        return result


class ForgeSuccessEnvelope[ResultSchema](StrictSchemaModel):
    """Successful versioned Forge reply with a typed operation result."""

    forge_api: Annotated[ForgeApiVersion, Field(description="Forge command API version.")]
    request_id: Annotated[ForgeUUID, Field(description="Request identity echoed by Forge.")]
    ok: Annotated[ForgeSuccessFlag, Field(description="Forge command succeeded.")]
    result: Annotated[ResultSchema, Field(description="Operation-specific result payload.")]
