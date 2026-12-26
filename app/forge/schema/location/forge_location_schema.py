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
    ForgeLocationRemovalStateKindEnum,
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


class ForgeLocationRemoveModePurgeMissing(StrictSchemaModel):
    """Permanently purge a Location row whose root directory no longer exists on disk."""

    kind: Annotated[
        Literal[ForgeLocationRemovalModeKindEnum.PURGE_MISSING],
        Field(description="Missing-root purge removal mode discriminator."),
    ]


class ForgeLocationRemoveStateAbsent(StrictSchemaModel):
    """Expected Location-root state when the physical root is absent."""

    kind: Annotated[
        Literal[ForgeLocationRemovalStateKindEnum.ABSENT],
        Field(description="Absent Location-root state discriminator."),
    ]


class ForgeLocationRemoveStateUninitialized(StrictSchemaModel):
    """Expected Location-root state when no Forge workspace metadata exists."""

    kind: Annotated[
        Literal[ForgeLocationRemovalStateKindEnum.UNINITIALIZED],
        Field(description="Uninitialized Location-root state discriminator."),
    ]


class ForgeLocationRemoveStateWorkspace(StrictSchemaModel):
    """Expected Location-root state when a specific Workspace revision is present."""

    kind: Annotated[
        Literal[ForgeLocationRemovalStateKindEnum.WORKSPACE],
        Field(description="Registered Workspace state discriminator."),
    ]
    workspace_id: Annotated[ForgeUUID, Field(description="Expected Workspace UUID.")]
    workspace_revision: Annotated[Int64, Field(description="Expected Workspace revision.", ge=1)]


class ForgeLocationRemoveModeDeleteState(StrictSchemaModel):
    """Confirm physical root fingerprint/state, remove Forge state, and disable the Location."""

    kind: Annotated[
        Literal[ForgeLocationRemovalModeKindEnum.DELETE_STATE],
        Field(description="Delete-state removal mode discriminator."),
    ]
    expected_root_fingerprint: Annotated[
        str,
        Field(
            description="Expected 32-character hex root fingerprint.",
            min_length=32,
            max_length=32,
        ),
    ]
    expected_state: Annotated[
        ForgeLocationRemoveStateAbsent
        | ForgeLocationRemoveStateUninitialized
        | ForgeLocationRemoveStateWorkspace,
        Field(description="Expected Location-root state prior to removal."),
    ]


class ForgeLocationRemovePayload(StrictSchemaModel):
    """Closed payload accepted by Forge location.remove."""

    location_id: Annotated[ForgeUUID, Field(description="Target registered Location UUID.")]
    expected_revision: Annotated[Int64, Field(description="Expected Location revision.", ge=1)]
    mode: Annotated[
        ForgeLocationRemoveModeListOnly
        | ForgeLocationRemoveModeDeleteState
        | ForgeLocationRemoveModePurgeMissing,
        Field(description="Closed Location removal mode."),
    ]


class ForgeLocationRemoveRequest(ForgeCommandRequest[ForgeLocationRemovePayload]):
    """Versioned location.remove command request."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.LOCATION_REMOVE],
        Field(description="This route executes location.remove."),
    ]


class ForgeLocationRemoveResult(StrictSchemaModel):
    """Result object returned by Forge location.remove."""

    location: Annotated[
        ForgeLocationEntry,
        Field(description="Updated or purged Location record."),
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
