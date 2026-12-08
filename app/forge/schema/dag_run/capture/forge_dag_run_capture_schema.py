"""Strict Forge DAG-run member capture schema contracts."""

from typing import Annotated, Literal

from pydantic import Field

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


class ForgeDagRunMemberOutputResult(StrictSchemaModel):
    """Captured member workspace output receipt."""

    dag_run_id: Annotated[ForgeUUID, Field(description="DAG run owning the member output.")]
    member_id: Annotated[ForgeUUID, Field(description="Member that produced the output.")]
    mode: Annotated[DagRunWorkspaceMode, Field(description="Workspace isolation mode.")]
    input_commit_oid: Annotated[str, Field(description="Input commit used by the member.")]
    output_commit_oid: Annotated[str, Field(description="Captured output commit.")]
    initial_tree_blake3: Annotated[str, Field(description="Initial workspace tree digest.")]
    final_tree_blake3: Annotated[str, Field(description="Final workspace tree digest.")]
    final_file_count: Annotated[
        UInt64,
        Field(description="Number of files in the final tree."),
    ]
    changed_paths: Annotated[list[str], Field(description="Changed workspace-relative paths.")]
    diff_digest: Annotated[str, Field(description="Hexadecimal digest of the captured diff.")]
    captured_at_ms: Annotated[
        Int64,
        Field(description="Capture time in Unix milliseconds."),
    ]


class ForgeDagRunMemberCaptureRequest(StrictSchemaModel):
    """Capture one member's completed workspace output."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Revision-pinned Workspace scope.")]
    actor: Annotated[ForgeSessionActor, Field(description="Authenticated Forge session actor.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    member_id: Annotated[ForgeUUID, Field(description="DAG-run member identity.")]
    captured_at_ms: Annotated[
        Int64,
        Field(description="Capture time in Unix milliseconds."),
    ]


class ForgeDagRunMemberCaptureResult(ForgeDagRunMemberOutputResult):
    """Response for a member output capture."""


class ForgeDagRunMemberCaptureResponse(ForgeSuccessEnvelope[ForgeDagRunMemberCaptureResult]):
    """Successful envelope for capturing one member output."""


class ForgeDagRunMemberCaptureCommandRequest(ForgeCommandRequest[ForgeDagRunMemberCaptureRequest]):
    """Versioned member capture request with its route operation fixed."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.DAG_RUN_MEMBER_CAPTURE],
        Field(description="Forge operation selected by this route."),
    ]
