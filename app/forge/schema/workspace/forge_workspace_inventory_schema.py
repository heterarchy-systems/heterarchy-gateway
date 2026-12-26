"""Strict Forge workspace.inventory and workspace.find schema contracts."""

from typing import Annotated, Literal

from pydantic import Field

from app.forge.schema.envelope.forge_envelope_schema import (
    ForgeCommandRequest,
    ForgeSuccessEnvelope,
)
from app.forge.schema.types.forge_types import ForgeUUID, Int64
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    WorkspaceInventoryEntryStatusEnum,
)


class ForgeWorkspaceInventoryPayload(StrictSchemaModel):
    """Strict payload for reading registered workspace inventory under a Location revision."""

    location_id: Annotated[ForgeUUID, Field(description="Registered Location identity.")]
    expected_revision: Annotated[Int64, Field(description="Expected Location revision.")]


class ForgeRegisteredWorkspaceDetails(StrictSchemaModel):
    """Registered workspace identity and base64url root path returned by Forge."""

    workspace_id: Annotated[ForgeUUID, Field(description="Durable Workspace identity.")]
    workspace_revision: Annotated[Int64, Field(description="Current Workspace revision.")]
    location_id: Annotated[ForgeUUID, Field(description="Owning Location identity.")]
    root_path_base64: Annotated[
        str,
        Field(
            description="URL-safe unpadded base64 encoding of the canonical workspace root path."
        ),
    ]
    root_fingerprint: Annotated[str, Field(description="Workspace root fingerprint hex.")]
    created_at_ms: Annotated[Int64, Field(description="Workspace creation time in Unix ms.")]
    updated_at_ms: Annotated[Int64, Field(description="Workspace update time in Unix ms.")]


class ForgeRegisteredInventoryEntry(StrictSchemaModel):
    """Available registered Workspace inventory item."""

    status: Annotated[
        Literal[WorkspaceInventoryEntryStatusEnum.REGISTERED],
        Field(description="Inventory entry discriminator indicating a registered workspace."),
    ]
    locator: Annotated[str, Field(description="Canonical Source workspace locator.")]
    workspace: Annotated[
        ForgeRegisteredWorkspaceDetails,
        Field(description="Registered workspace metadata and root path."),
    ]
    display_name: Annotated[str, Field(description="Display name of the Workspace.")]


class ForgeUnavailableInventoryEntry(StrictSchemaModel):
    """Unavailable Workspace candidate encountered during inventory discovery."""

    status: Annotated[
        Literal[WorkspaceInventoryEntryStatusEnum.UNAVAILABLE],
        Field(description="Inventory entry discriminator indicating an unavailable workspace."),
    ]
    locator: Annotated[str, Field(description="Canonical Source workspace locator.")]
    reason: Annotated[str, Field(description="Reason the candidate is unavailable.")]
    known_workspace_id: Annotated[
        ForgeUUID | None,
        Field(description="Previously known Workspace UUID when available, or null."),
    ]


type ForgeWorkspaceInventoryEntry = Annotated[
    ForgeRegisteredInventoryEntry | ForgeUnavailableInventoryEntry,
    Field(discriminator="status"),
]


class ForgeWorkspaceInventoryResult(StrictSchemaModel):
    """Workspace inventory collection returned by workspace.inventory."""

    location_id: Annotated[ForgeUUID, Field(description="Inspected Location identity.")]
    location_revision: Annotated[Int64, Field(description="Observed Location revision.")]
    entries: Annotated[
        list[ForgeWorkspaceInventoryEntry],
        Field(description="Registered and unavailable workspace entries."),
    ]


class ForgeWorkspaceInventoryRequest(ForgeCommandRequest[ForgeWorkspaceInventoryPayload]):
    """Versioned workspace.inventory command request."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.WORKSPACE_INVENTORY],
        Field(description="This route executes workspace.inventory."),
    ]


class ForgeWorkspaceInventoryResponse(ForgeSuccessEnvelope[ForgeWorkspaceInventoryResult]):
    """Successful workspace.inventory response envelope."""


class ForgeWorkspaceFindPayload(StrictSchemaModel):
    """Strict payload for finding one registered workspace across all enabled Locations."""

    workspace_id: Annotated[ForgeUUID, Field(description="Workspace identity to find.")]


class ForgeWorkspaceFindRequest(ForgeCommandRequest[ForgeWorkspaceFindPayload]):
    """Versioned workspace.find command request."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.WORKSPACE_FIND],
        Field(description="This command executes workspace.find."),
    ]


class ForgeWorkspaceFindResult(StrictSchemaModel):
    """Owning Location and the single registered entry returned by workspace.find."""

    location_id: Annotated[ForgeUUID, Field(description="Location holding the Workspace.")]
    location_revision: Annotated[Int64, Field(description="Observed Location revision.")]
    entries: Annotated[
        list[ForgeRegisteredInventoryEntry],
        Field(description="Exactly one registered entry.", min_length=1, max_length=1),
    ]
