"""Strict Forge DAG-run convergence schema contracts."""

from typing import Annotated, Literal

from pydantic import Field

from app.forge.schema.envelope.forge_envelope_schema import (
    ForgeCommandRequest,
    ForgeSessionActor,
    ForgeSuccessEnvelope,
    ForgeWorkspaceScope,
)
from app.forge.schema.types.forge_types import ForgeUUID
from app.shared.base_schema import StrictRootSchemaModel, StrictSchemaModel
from app.shared.ingredient_element.forge.forge_enums import (
    DagRunConvergenceStatusEnum,
    ForgeCommandOpEnum,
)
from app.shared.types.wire_scalar_types import Int64


class ForgeDagRunConvergenceCandidate(StrictSchemaModel):
    """One expected member output considered during convergence."""

    member_id: Annotated[ForgeUUID, Field(description="DAG-run member identity.")]
    expected_output_commit_oid: Annotated[
        str,
        Field(
            min_length=1,
            description="Required expected member output commit OID for convergence fencing.",
        ),
    ]
    expected_diff_digest: Annotated[
        str,
        Field(
            min_length=1,
            description="Required expected hexadecimal member diff digest for convergence fencing.",
        ),
    ]


class ForgeDagRunConvergeRequest(StrictSchemaModel):
    """Converge captured outputs for one DAG run."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Revision-pinned Workspace scope.")]
    actor: Annotated[ForgeSessionActor, Field(description="Authenticated Forge session actor.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    candidates: Annotated[
        list[ForgeDagRunConvergenceCandidate],
        Field(description="Member outputs to compare, capped at 64 entries.", max_length=64),
    ]
    observed_at_ms: Annotated[
        Int64,
        Field(description="Observation time in Unix milliseconds."),
    ]


class ForgeDagRunConvergedResult(StrictSchemaModel):
    """Successful convergence result."""

    status: Annotated[
        Literal[DagRunConvergenceStatusEnum.CONVERGED],
        Field(description="Converged result discriminator."),
    ]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    converged_commit_oid: Annotated[str, Field(description="Converged commit identity.")]
    converged_tree_blake3: Annotated[str, Field(description="Converged tree digest.")]
    converged_diff_digest: Annotated[str, Field(description="Converged diff digest.")]
    changed_files: Annotated[list[str], Field(description="Paths changed by convergence.")]


class ForgeDagRunConflictResult(StrictSchemaModel):
    """Conflict result produced by a valid convergence operation."""

    status: Annotated[
        Literal[DagRunConvergenceStatusEnum.CONFLICT],
        Field(description="Conflicting result discriminator."),
    ]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    conflicting_member_id: Annotated[ForgeUUID, Field(description="Member whose output conflicts.")]
    details: Annotated[list[str], Field(description="Source conflict details.")]


ForgeDagRunConvergenceResult = Annotated[
    ForgeDagRunConvergedResult | ForgeDagRunConflictResult,
    Field(description="Tagged convergence success or conflict result."),
]


class ForgeDagRunConvergeResult(StrictRootSchemaModel[ForgeDagRunConvergenceResult]):
    """Response for convergence, whose domain conflict is a successful result."""


class ForgeDagRunConvergeResponse(ForgeSuccessEnvelope[ForgeDagRunConvergeResult]):
    """Successful envelope for a tagged convergence result."""


class ForgeDagRunConvergeCommandRequest(ForgeCommandRequest[ForgeDagRunConvergeRequest]):
    """Versioned convergence request with its route operation fixed."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.DAG_RUN_CONVERGE],
        Field(description="Forge operation selected by this route."),
    ]
