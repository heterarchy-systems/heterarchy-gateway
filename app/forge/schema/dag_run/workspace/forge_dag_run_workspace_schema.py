"""Strict Forge DAG-run workspace schema contracts."""

from typing import Annotated, Literal

from pydantic import Field

from app.forge.schema.dag_run.capture.forge_dag_run_capture_schema import (
    ForgeDagRunMemberOutputResult,
)
from app.forge.schema.envelope.forge_envelope_schema import (
    ForgeCommandRequest,
    ForgeSessionActor,
    ForgeSuccessEnvelope,
    ForgeWorkspaceScope,
)
from app.forge.schema.types.forge_types import DagRunWorkspaceMode, ForgeUUID
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum
from app.shared.types.wire_scalar_types import Int64, UInt64


class ForgeDagRunWorkspaceReceiptResult(StrictSchemaModel):
    """Provisioned member workspace receipt."""

    dag_run_id: Annotated[ForgeUUID, Field(description="DAG run owning the workspace.")]
    member_id: Annotated[ForgeUUID, Field(description="Member owning the workspace.")]
    mode: Annotated[DagRunWorkspaceMode, Field(description="Workspace isolation mode.")]
    worktree_path: Annotated[str, Field(description="Confined member worktree path.")]
    provisioned_at_ms: Annotated[
        Int64,
        Field(description="Provision time in Unix milliseconds."),
    ]
    initial_tree_blake3: Annotated[str, Field(description="Initial workspace tree digest.")]
    initial_file_count: Annotated[
        UInt64,
        Field(description="Number of files in the initial tree."),
    ]
    input_commit_oid: Annotated[str, Field(description="Input commit used for provisioning.")]
    source_scope_digest: Annotated[
        str | None,
        Field(description="Member source scope digest, omitted by Forge without a scoped source."),
    ]
    completed: Annotated[
        ForgeDagRunMemberOutputResult | None,
        Field(description="Completed member output, omitted by Forge while incomplete."),
    ]


class ForgeDagRunWorkspaceProvisionRequest(StrictSchemaModel):
    """Provision one DAG-run member workspace through Forge."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Revision-pinned Workspace scope.")]
    actor: Annotated[ForgeSessionActor, Field(description="Authenticated Forge session actor.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    member_id: Annotated[ForgeUUID, Field(description="DAG-run member identity.")]
    mode: Annotated[DagRunWorkspaceMode, Field(description="Workspace isolation mode.")]
    candidate_commit_oid: Annotated[
        str | None,
        Field(description="Optional candidate commit used to seed the workspace."),
    ]
    observed_at_ms: Annotated[
        Int64,
        Field(description="Observation time in Unix milliseconds."),
    ]


class ForgeDagRunWorkspaceProvisionResponse(
    ForgeSuccessEnvelope[ForgeDagRunWorkspaceReceiptResult]
):
    """Successful envelope for provisioning one DAG-run member workspace."""


class ForgeDagRunWorkspaceGetRequest(StrictSchemaModel):
    """Read one DAG-run member workspace receipt."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Revision-pinned Workspace scope.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    member_id: Annotated[ForgeUUID, Field(description="DAG-run member identity.")]


class ForgeDagRunWorkspaceGetResult(StrictSchemaModel):
    """Workspace lookup result, including its source presence flag."""

    workspace_id: Annotated[ForgeUUID, Field(description="Workspace identity.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    member_id: Annotated[ForgeUUID, Field(description="DAG-run member identity.")]
    found: Annotated[bool, Field(description="Whether a provisioned workspace receipt exists.")]
    receipt: Annotated[
        ForgeDagRunWorkspaceReceiptResult | None,
        Field(description="Workspace receipt, omitted by Forge when absent."),
    ]


class ForgeDagRunPurgeRequest(StrictSchemaModel):
    """Purge a DAG-run workspace projection."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Revision-pinned Workspace scope.")]
    actor: Annotated[ForgeSessionActor, Field(description="Authenticated Forge session actor.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]


class ForgeDagRunPurgeResult(StrictSchemaModel):
    """Result of a DAG-run workspace purge."""

    workspace_id: Annotated[ForgeUUID, Field(description="Workspace identity.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    purged: Annotated[bool, Field(description="Whether the DAG-run workspace was purged.")]


class ForgeDagRunWorkspaceGetResponse(ForgeSuccessEnvelope[ForgeDagRunWorkspaceGetResult]):
    """Successful envelope for reading one DAG-run member workspace."""


class ForgeDagRunPurgeResponse(ForgeSuccessEnvelope[ForgeDagRunPurgeResult]):
    """Successful envelope for a DAG-run workspace purge."""


class ForgeDagRunWorkspaceProvisionCommandRequest(
    ForgeCommandRequest[ForgeDagRunWorkspaceProvisionRequest]
):
    """Versioned provision request with the operation fixed by its route."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.DAG_RUN_WORKSPACE_PROVISION],
        Field(description="Forge operation selected by this route."),
    ]


class ForgeDagRunWorkspaceGetCommandRequest(ForgeCommandRequest[ForgeDagRunWorkspaceGetRequest]):
    """Versioned workspace lookup request with its route operation fixed."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.DAG_RUN_WORKSPACE_GET],
        Field(description="Forge operation selected by this route."),
    ]


class ForgeDagRunPurgeCommandRequest(ForgeCommandRequest[ForgeDagRunPurgeRequest]):
    """Versioned purge request with its route operation fixed."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.DAG_RUN_PURGE],
        Field(description="Forge operation selected by this route."),
    ]
