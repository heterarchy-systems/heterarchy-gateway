"""Strict Forge DAG-run identity schema contracts."""

from typing import Annotated

from pydantic import Field

from app.forge.schema.types.forge_types import DagRunWorkspaceMode, ForgeUUID
from app.shared.base_schema import StrictSchemaModel


class ForgeDagRunMemberIdentity(StrictSchemaModel):
    """Echoed DAG-run and member identity."""

    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    member_id: Annotated[ForgeUUID, Field(description="DAG-run member identity.")]


class ForgeDagRunIdentity(StrictSchemaModel):
    """Echoed DAG-run identity."""

    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]


class ForgeDagRunMemberModeIdentity(StrictSchemaModel):
    """Echoed DAG-run, member, and workspace mode."""

    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    member_id: Annotated[ForgeUUID, Field(description="DAG-run member identity.")]
    mode: Annotated[DagRunWorkspaceMode, Field(description="Workspace isolation mode.")]


class ForgeDagRunWorkspaceIdentity(StrictSchemaModel):
    """Echoed Workspace, DAG-run, and member identity."""

    workspace_id: Annotated[ForgeUUID, Field(description="Workspace identity.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    member_id: Annotated[ForgeUUID, Field(description="DAG-run member identity.")]


class ForgeDagRunWorkspaceRunIdentity(StrictSchemaModel):
    """Echoed Workspace and DAG-run identity."""

    workspace_id: Annotated[ForgeUUID, Field(description="Workspace identity.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]


class ForgeDagRunSettlementReceiptIdentity(StrictSchemaModel):
    """Settlement identity and commit fields echoed by Forge."""

    settlement_id: Annotated[str, Field(description="Settlement identity string.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    converged_commit_oid: Annotated[str, Field(description="Converged commit identity.")]


class ForgeDagRunWorkspaceModeIdentity(StrictSchemaModel):
    """Echoed workspace isolation mode identity."""

    mode: Annotated[DagRunWorkspaceMode, Field(description="Workspace isolation mode.")]
