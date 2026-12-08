"""Strict input variants for Forge-authorized DAG-run turn dispatch."""

from typing import Annotated

from pydantic import AliasChoices, Field

from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.mixed_module.schema.types.mixed_types import ConsoleChatApprovalMode
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.orchestration.schema.types.autonomy_types import PositiveInt64
from app.orchestration.schema.types.dag_run_types import NonNilDagRunUUID
from app.shared.base_schema import StrictSchemaModel


class _ForgeDispatchDagRunTurnBase(StrictSchemaModel):
    """Required source lease and snapshot identity shared by all input shapes."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Current Forge Workspace scope.")]
    writer_lease_id: Annotated[
        NonNilDagRunUUID, Field(alias="writerLeaseId", description="Forge Writer Lease UUID.")
    ]
    expected_lease_revision: Annotated[
        PositiveInt64, Field(alias="expectedLeaseRevision", description="Observed lease revision.")
    ]
    expected_forge_session_id: Annotated[
        NonNilDagRunUUID,
        Field(alias="expectedForgeSessionId", description="Observed lease owner session."),
    ]
    snapshot_request_id: Annotated[
        NonNilDagRunUUID, Field(alias="snapshotRequestId", description="Snapshot request UUID.")
    ]
    snapshot_id: Annotated[
        NonNilDagRunUUID, Field(alias="snapshotId", description="Execution snapshot UUID.")
    ]


class ForgeDispatchDagRunTurnLegacyRequest(_ForgeDispatchDagRunTurnBase):
    """Legacy Page payload with no permission controls, resolved read-only by the app."""


class ForgeDispatchDagRunTurnApprovalModeRequest(_ForgeDispatchDagRunTurnBase):
    """Payload with an approval mode and no explicit permission override."""

    approval_mode: Annotated[
        ConsoleChatApprovalMode,
        Field(
            validation_alias=AliasChoices("approvalMode", "approval_mode"),
            serialization_alias="approvalMode",
            description="Execution approval mode (read-only, workspace-write, full-access).",
        ),
    ]


class ForgeDispatchDagRunTurnPermissionsRequest(_ForgeDispatchDagRunTurnBase):
    """Payload with explicit permissions and no selected approval mode."""

    permissions: Annotated[
        ExecutionPermissionsSchema | None,
        Field(description="Explicit execution permission flags, or null for least privilege."),
    ]


class ForgeDispatchDagRunTurnApprovalAndPermissionsRequest(_ForgeDispatchDagRunTurnBase):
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


class ForgeDispatchDagRunTurnSubagentsFields(StrictSchemaModel):
    """Explicit subagent execution toggle for Forge-authorized DAG-run dispatch."""

    allow_subagents: Annotated[
        bool,
        Field(
            alias="allowSubagents",
            description="Whether this node may invoke role-bounded subagents.",
        ),
    ]


class ForgeDispatchDagRunTurnLegacyWithSubagentsRequest(
    ForgeDispatchDagRunTurnLegacyRequest,
    ForgeDispatchDagRunTurnSubagentsFields,
):
    """Legacy Page payload with explicit subagent policy control."""


class ForgeDispatchDagRunTurnApprovalModeWithSubagentsRequest(
    ForgeDispatchDagRunTurnApprovalModeRequest,
    ForgeDispatchDagRunTurnSubagentsFields,
):
    """Payload with an approval mode and explicit subagent policy control."""


class ForgeDispatchDagRunTurnPermissionsWithSubagentsRequest(
    ForgeDispatchDagRunTurnPermissionsRequest,
    ForgeDispatchDagRunTurnSubagentsFields,
):
    """Payload with explicit permissions and explicit subagent policy control."""


class ForgeDispatchDagRunTurnApprovalAndPermissionsWithSubagentsRequest(
    ForgeDispatchDagRunTurnApprovalAndPermissionsRequest,
    ForgeDispatchDagRunTurnSubagentsFields,
):
    """Payload carrying approval mode, explicit permissions, and subagent policy control."""


type ForgeDispatchDagRunTurnRequest = (
    ForgeDispatchDagRunTurnApprovalAndPermissionsWithSubagentsRequest
    | ForgeDispatchDagRunTurnApprovalModeWithSubagentsRequest
    | ForgeDispatchDagRunTurnPermissionsWithSubagentsRequest
    | ForgeDispatchDagRunTurnLegacyWithSubagentsRequest
    | ForgeDispatchDagRunTurnApprovalAndPermissionsRequest
    | ForgeDispatchDagRunTurnApprovalModeRequest
    | ForgeDispatchDagRunTurnPermissionsRequest
    | ForgeDispatchDagRunTurnLegacyRequest
)
