"""Strict input variants for Forge-authorized Swarm turn dispatch."""

from typing import Annotated

from pydantic import AliasChoices, Field

from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.mixed_module.schema.types.mixed_types import ConsoleChatApprovalMode
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.orchestration.schema.types.autonomy_types import PositiveInt64
from app.orchestration.schema.types.swarm_types import NonNilSwarmUUID
from app.shared.base_schema import StrictSchemaModel


class _ForgeDispatchSwarmTurnBase(StrictSchemaModel):
    """Required source lease and snapshot identity shared by all input shapes."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Current Forge Workspace scope.")]
    writer_lease_id: Annotated[
        NonNilSwarmUUID, Field(alias="writerLeaseId", description="Forge Writer Lease UUID.")
    ]
    expected_lease_revision: Annotated[
        PositiveInt64, Field(alias="expectedLeaseRevision", description="Observed lease revision.")
    ]
    expected_forge_session_id: Annotated[
        NonNilSwarmUUID,
        Field(alias="expectedForgeSessionId", description="Observed lease owner session."),
    ]
    snapshot_request_id: Annotated[
        NonNilSwarmUUID, Field(alias="snapshotRequestId", description="Snapshot request UUID.")
    ]
    snapshot_id: Annotated[
        NonNilSwarmUUID, Field(alias="snapshotId", description="Execution snapshot UUID.")
    ]


class ForgeDispatchSwarmTurnLegacyRequest(_ForgeDispatchSwarmTurnBase):
    """Legacy Page payload with no permission controls, resolved read-only by the app."""


class ForgeDispatchSwarmTurnApprovalModeRequest(_ForgeDispatchSwarmTurnBase):
    """Payload with an approval mode and no explicit permission override."""

    approval_mode: Annotated[
        ConsoleChatApprovalMode,
        Field(
            validation_alias=AliasChoices("approvalMode", "approval_mode"),
            serialization_alias="approvalMode",
            description="Execution approval mode (read-only, workspace-write, full-access).",
        ),
    ]


class ForgeDispatchSwarmTurnPermissionsRequest(_ForgeDispatchSwarmTurnBase):
    """Payload with explicit permissions and no selected approval mode."""

    permissions: Annotated[
        ExecutionPermissionsSchema | None,
        Field(description="Explicit execution permission flags, or null for least privilege."),
    ]


class ForgeDispatchSwarmTurnApprovalAndPermissionsRequest(_ForgeDispatchSwarmTurnBase):
    """Payload carrying both a permission ceiling and optional explicit restrictions."""

    approval_mode: Annotated[
        ConsoleChatApprovalMode,
        Field(
            validation_alias=AliasChoices("approvalMode", "approval_mode"),
            serialization_alias="approvalMode",
            description="Execution approval mode (read-only, workspace-write, full-access).",
        ),
    ]
    permissions: Annotated[
        ExecutionPermissionsSchema | None,
        Field(description="Explicit execution permission flags, or null to use approval mode."),
    ]


class ForgeDispatchSwarmTurnSubagentsFields(StrictSchemaModel):
    """Explicit subagent execution toggle for Forge-authorized Swarm dispatch."""

    allow_subagents: Annotated[
        bool,
        Field(
            alias="allowSubagents",
            description="Whether this node may invoke role-bounded subagents.",
        ),
    ]


class ForgeDispatchSwarmTurnLegacyWithSubagentsRequest(
    ForgeDispatchSwarmTurnLegacyRequest,
    ForgeDispatchSwarmTurnSubagentsFields,
):
    """Legacy Page payload with explicit subagent policy control."""


class ForgeDispatchSwarmTurnApprovalModeWithSubagentsRequest(
    ForgeDispatchSwarmTurnApprovalModeRequest,
    ForgeDispatchSwarmTurnSubagentsFields,
):
    """Payload with an approval mode and explicit subagent policy control."""


class ForgeDispatchSwarmTurnPermissionsWithSubagentsRequest(
    ForgeDispatchSwarmTurnPermissionsRequest,
    ForgeDispatchSwarmTurnSubagentsFields,
):
    """Payload with explicit permissions and explicit subagent policy control."""


class ForgeDispatchSwarmTurnApprovalAndPermissionsWithSubagentsRequest(
    ForgeDispatchSwarmTurnApprovalAndPermissionsRequest,
    ForgeDispatchSwarmTurnSubagentsFields,
):
    """Payload carrying approval mode, explicit permissions, and subagent policy control."""


type ForgeDispatchSwarmTurnRequest = (
    ForgeDispatchSwarmTurnApprovalAndPermissionsWithSubagentsRequest
    | ForgeDispatchSwarmTurnApprovalModeWithSubagentsRequest
    | ForgeDispatchSwarmTurnPermissionsWithSubagentsRequest
    | ForgeDispatchSwarmTurnLegacyWithSubagentsRequest
    | ForgeDispatchSwarmTurnApprovalAndPermissionsRequest
    | ForgeDispatchSwarmTurnApprovalModeRequest
    | ForgeDispatchSwarmTurnPermissionsRequest
    | ForgeDispatchSwarmTurnLegacyRequest
)
