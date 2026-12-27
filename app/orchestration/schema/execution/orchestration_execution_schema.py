"""Shared strict Orchestration execution wire schemas."""

from typing import Annotated

from pydantic import Field

from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    ExecutionPermissionsDto,
    ExecutionPreferenceDto,
)
from app.orchestration.schema.types.orchestration_types import (
    ExecutionPreference,
    PrincipalKind,
    UInt64,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.wire_scalar_types import NonNilWireUUID


class ExecutionPreferenceSchema(StrictSchemaModel):
    """Reusable Agent Profile CLI execution preference."""

    cli_engine: Annotated[
        ExecutionPreference,
        Field(alias="cliEngine", description="Supported local CLI execution engine."),
    ]
    preferred_model: Annotated[
        str,
        Field(alias="preferredModel", description="Preferred model identifier."),
    ]
    preferred_reasoning: Annotated[
        str | None,
        Field(alias="preferredReasoning", description="Preferred reasoning level or null."),
    ]
    capabilities: Annotated[
        list[str],
        Field(description="Capability labels available to the execution."),
    ]
    role_prompt_digest_hex: Annotated[
        str | None,
        Field(alias="rolePromptDigestHex", description="Role prompt SHA-256 digest or null."),
    ]

    def to_inner_dto(self) -> ExecutionPreferenceDto:
        """Convert the validated preference to its immutable DTO.

        Args:
            None.
        Return:
            Immutable execution preference DTO.
        """
        result = ExecutionPreferenceDto(
            cli_engine=CliEngineEnum(self.cli_engine),
            preferred_model=self.preferred_model,
            preferred_reasoning=self.preferred_reasoning,
            capabilities=tuple(self.capabilities),
            role_prompt_digest_hex=self.role_prompt_digest_hex,
        )
        return result


class PrincipalIdentitySchema(StrictSchemaModel):
    """Three-way principal discriminator used in execution identities."""

    kind: Annotated[PrincipalKind, Field(description="Authenticated principal kind.")]
    id: Annotated[str, Field(description="Principal identifier or empty trusted-stdio value.")]


class ExecutionPermissionsSchema(StrictSchemaModel):
    """Explicit sandbox permissions frozen for an execution attempt."""

    allow_workspace_write: Annotated[
        bool,
        Field(alias="allowWorkspaceWrite", description="Allow workspace writes."),
    ]
    allow_local_shell: Annotated[
        bool,
        Field(alias="allowLocalShell", description="Allow local shell access."),
    ]
    allow_network: Annotated[
        bool,
        Field(alias="allowNetwork", description="Allow network access."),
    ]

    def to_inner_dto(self) -> ExecutionPermissionsDto:
        """Convert validated permission flags to their immutable DTO.

        Args:
            None.
        Return:
            Immutable execution permissions DTO.
        """
        result = ExecutionPermissionsDto(
            allow_workspace_write=self.allow_workspace_write,
            allow_local_shell=self.allow_local_shell,
            allow_network=self.allow_network,
        )
        return result


class PurgeExecutionSnapshotsCombinedRequest(StrictSchemaModel):
    """Purge retained outputs for explicit snapshot IDs and a DAG run."""

    snapshot_ids: Annotated[
        list[NonNilWireUUID],
        Field(
            alias="snapshotIds",
            max_length=256,
            description="Bounded list of execution snapshot UUIDs to purge.",
        ),
    ]
    dag_run_id: Annotated[
        NonNilWireUUID,
        Field(
            alias="dagRunId",
            description="DAG run UUID whose execution snapshot outputs to purge.",
        ),
    ]


class PurgeExecutionSnapshotsByIdsRequest(StrictSchemaModel):
    """Purge retained outputs for one or more explicit execution snapshot UUIDs."""

    snapshot_ids: Annotated[
        list[NonNilWireUUID],
        Field(
            alias="snapshotIds",
            min_length=1,
            max_length=256,
            description="Non-empty bounded list of execution snapshot UUIDs to purge.",
        ),
    ]


class PurgeExecutionSnapshotsByDagRunRequest(StrictSchemaModel):
    """Purge all retained execution snapshot outputs associated with a DAG run."""

    dag_run_id: Annotated[
        NonNilWireUUID,
        Field(
            alias="dagRunId",
            description="DAG run UUID whose execution snapshot outputs to purge.",
        ),
    ]


type PurgeExecutionSnapshotsRequest = (
    PurgeExecutionSnapshotsCombinedRequest
    | PurgeExecutionSnapshotsByIdsRequest
    | PurgeExecutionSnapshotsByDagRunRequest
)


class PurgeExecutionSnapshotsResponse(StrictSchemaModel):
    """Receipt reporting how many execution snapshot outputs were purged."""

    purged_count: Annotated[
        UInt64,
        Field(
            alias="purgedCount",
            description="Number of retained execution snapshot outputs purged from RAM or disk.",
        ),
    ]
