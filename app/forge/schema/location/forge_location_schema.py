"""Strict forge location schema contracts."""

from typing import Annotated, Literal

from pydantic import Field

from app.forge.schema.envelope.forge_envelope_schema import (
    ForgeCommandRequest,
    ForgeSuccessEnvelope,
)
from app.forge.schema.types.forge_types import (
    ForgeFailureFlag,
    ForgeLocationRemovalCleanup,
    ForgeUUID,
    Int64,
    LocationState,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeLocationRemovalModeKindEnum,
)


class ForgeLocationListPayload(StrictSchemaModel):
    """The location.list command has an empty, closed payload."""


class ForgeLocationEntry(StrictSchemaModel):
    """One registered Forge Location."""

    location_id: Annotated[ForgeUUID, Field(description="Registered Location identity.")]
    display_name: Annotated[str, Field(description="Display name of the Location.")]
    revision: Annotated[Int64, Field(description="Current Location revision.")]
    state: Annotated[LocationState, Field(description="Location lifecycle state.")]


class ForgeLocationListResult(StrictSchemaModel):
    """Registered Location collection returned by location.list."""

    entries: Annotated[list[ForgeLocationEntry], Field(description="Registered Locations.")]


class ForgeLocationListRequest(ForgeCommandRequest[ForgeLocationListPayload]):
    """Versioned location.list command request."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.LOCATION_LIST],
        Field(description="This route executes location.list."),
    ]


class ForgeLocationListResponse(ForgeSuccessEnvelope[ForgeLocationListResult]):
    """Successful location.list response envelope."""


class ForgeLocationRemoveModeListOnly(StrictSchemaModel):
    """Disable the registered Location listing while preserving all files on disk."""

    kind: Annotated[
        Literal[ForgeLocationRemovalModeKindEnum.LIST_ONLY],
        Field(description="List-only removal mode discriminator."),
    ]


class ForgeLocationRemovePayload(StrictSchemaModel):
    """Closed payload accepted by Forge location.remove."""

    location_id: Annotated[ForgeUUID, Field(description="Target registered Location UUID.")]
    expected_revision: Annotated[Int64, Field(description="Expected Location revision.", ge=1)]
    mode: Annotated[
        ForgeLocationRemoveModeListOnly,
        Field(description="List-only Location removal mode."),
    ]


class ForgeLocationRemoveRequest(ForgeCommandRequest[ForgeLocationRemovePayload]):
    """Versioned location.remove command request."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.LOCATION_REMOVE],
        Field(description="This route executes location.remove."),
    ]


class ForgeRemovedLocation(ForgeLocationEntry):
    """Full Location record that Forge returns only from location.remove."""

    root_path_base64: Annotated[
        str,
        Field(description="URL-safe unpadded base64 encoding of the canonical Location root path."),
    ]
    created_at_ms: Annotated[Int64, Field(description="Location creation time in Unix ms.")]
    updated_at_ms: Annotated[Int64, Field(description="Location update time in Unix ms.")]


class ForgeLocationRemoveResult(StrictSchemaModel):
    """Result object returned by Forge location.remove."""

    location: Annotated[
        ForgeRemovedLocation,
        Field(description="Updated Location record."),
    ]
    cleanup: Annotated[
        ForgeLocationRemovalCleanup,
        Field(description="Closed cleanup classification performed by Forge."),
    ]
    retry_authorized: Annotated[
        ForgeFailureFlag,
        Field(description="Always false: callers must not blindly retry removed revisions."),
    ]
    request_equivalence_proven: Annotated[
        ForgeFailureFlag,
        Field(description="Always false: observation does not prove historical equivalence."),
    ]


class ForgeLocationRemoveResponse(ForgeSuccessEnvelope[ForgeLocationRemoveResult]):
    """Successful location.remove response envelope."""
