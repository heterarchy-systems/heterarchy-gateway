"""Strict request contracts for 2-tier Organization Collaboration routes."""

from typing import Annotated
from uuid import UUID

from pydantic import Field, JsonValue, field_validator, model_validator

from app.orchestration.application.inner_dto.organization_collab.organization_collab_inner_dto import (
    OrganizationCollabLaunchCommandDto,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_mcp_schema import (
    LaunchDagRunMcpServerSchema,
    require_unique_mcp_server_ids,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.orchestration.schema.types.organization_collab_types import (
    CollabMaxRejectionRounds,
    NonBlankCollabText,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.dag_run_enums import MAX_DAG_RUN_MCP_SERVERS
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

_LAUNCH_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("title", None),
    ("teamIds", None),
    ("ceoFullDelegation", False),
    ("maxPeerRejectionRounds", None),
    ("permissions", None),
    ("defaultWorktreePath", None),
    ("mcpServers", None),
)


class OrganizationCollabLaunchRequest(StrictSchemaModel):
    """Launch or replay a 2-tier Organization collaboration session."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Canonical non-nil idempotency request UUID."),
    ]
    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Target Workspace UUID for sandbox & MCP scope."),
    ]
    title: Annotated[
        NonBlankCollabText | None,
        Field(description="Optional nonblank collaboration session display title."),
    ]
    prompt: Annotated[
        NonBlankCollabText,
        Field(description="Nonblank goal prompt driving the 2-tier Organization collaboration."),
    ]
    team_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID] | None,
        Field(
            alias="teamIds",
            description="Optional explicit participating Team UUIDs; omit or [] for CEO autonomous selection.",
        ),
    ]
    ceo_full_delegation: Annotated[
        bool,
        Field(
            alias="ceoFullDelegation",
            description="Explicit UI switch enabling CEO arbitration within sandbox; fail-closed False by default.",
        ),
    ]
    max_peer_rejection_rounds: Annotated[
        CollabMaxRejectionRounds | None,
        Field(
            alias="maxPeerRejectionRounds",
            description="Optional peer rejection round cap (0..=4).",
        ),
    ]
    permissions: Annotated[
        ExecutionPermissionsSchema | None,
        Field(description="Optional explicit execution permission flags."),
    ]
    default_worktree_path: Annotated[
        NonBlankCollabText | None,
        Field(
            alias="defaultWorktreePath",
            description="Optional default host workspace worktree directory path.",
        ),
    ]
    mcp_servers: Annotated[
        list[LaunchDagRunMcpServerSchema] | None,
        Field(
            alias="mcpServers",
            max_length=MAX_DAG_RUN_MCP_SERVERS,
            description="Optional workspace-scoped R2 MCP server definitions (at most 16).",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional launch keys before strict validation.

        Args:
            value: Unvalidated collaboration launch JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_LAUNCH_OPTIONAL_KEYS)
        return result

    @field_validator("team_ids")
    @classmethod
    def validate_unique_team_ids(cls, value: list[UUID] | None) -> list[UUID] | None:
        """Reject duplicate Team UUIDs in explicit collaboration staffing requests.

        Args:
            value: Optional list of participating Team UUIDs.
        Return:
            Unchanged validated list or None.
        """
        if value is not None and len(set(value)) != len(value):
            raise ValueError("Organization collaboration teamIds must not contain duplicates")
        result = value
        return result

    @field_validator("mcp_servers")
    @classmethod
    def validate_mcp_servers(
        cls,
        value: list[LaunchDagRunMcpServerSchema] | None,
    ) -> list[LaunchDagRunMcpServerSchema] | None:
        """Reject duplicate serverId entries in explicit mcpServers overrides.

        Args:
            value: Optional list of declared MCP server entries.
        Return:
            Unchanged validated list or None.
        """
        result = require_unique_mcp_server_ids(servers=value)
        return result

    def to_inner_dto(self) -> OrganizationCollabLaunchCommandDto:
        """Convert the validated launch request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable collaboration launch command DTO.
        """
        result = OrganizationCollabLaunchCommandDto(
            request_id=self.request_id,
            workspace_id=self.workspace_id,
            title=self.title,
            prompt=self.prompt,
            team_ids=tuple(self.team_ids) if self.team_ids is not None else None,
            ceo_full_delegation=self.ceo_full_delegation,
            max_peer_rejection_rounds=self.max_peer_rejection_rounds,
            permissions=(self.permissions.to_inner_dto() if self.permissions is not None else None),
            default_worktree_path=self.default_worktree_path,
            mcp_servers=(
                tuple(server.to_inner_dto() for server in self.mcp_servers)
                if self.mcp_servers is not None
                else None
            ),
        )
        return result
