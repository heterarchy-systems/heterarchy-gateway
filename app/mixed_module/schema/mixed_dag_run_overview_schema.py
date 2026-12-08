"""Strict public contract for the Mixed DAG-run overview."""

from typing import Annotated

from pydantic import Field, model_validator

from app.forge.schema.dag_run.settlement.forge_dag_run_settlement_schema import (
    ForgeDagRunSettlementGetResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    DagRunInspectionResponse,
    DagRunScopeIdentity,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import WireUUID


class MixedDagRunOverviewResponse(StrictSchemaModel):
    """Two independently validated source projections for one DAG run."""

    workspace_id: Annotated[
        WireUUID,
        Field(alias="workspaceId", description="Workspace identity in both projections."),
    ]
    dag_run_id: Annotated[
        WireUUID,
        Field(alias="dagRunId", description="DAG-run identity in both projections."),
    ]
    forge: Annotated[
        ForgeDagRunSettlementGetResponse,
        Field(description="Forge settlement receipt and outbox observation."),
    ]
    orchestration: Annotated[
        DagRunInspectionResponse,
        Field(description="Orchestration run, roster, panel, and verdict observation."),
    ]

    @model_validator(mode="after")
    def validate_projection_identities(self) -> MixedDagRunOverviewResponse:
        """Require both source legs to describe the same path identities.

        Args:
            None.
        Return:
            Validated combined source observation.
        """
        expected = DagRunScopeIdentity(
            workspace_id=self.workspace_id,
            dag_run_id=self.dag_run_id,
        )
        forge_identity = DagRunScopeIdentity(
            workspace_id=self.forge.result.workspace_id,
            dag_run_id=self.forge.result.dag_run_id,
        )
        orchestration_identity = DagRunScopeIdentity(
            workspace_id=self.orchestration.run.workspace_id,
            dag_run_id=self.orchestration.run.dag_run_id,
        )
        if forge_identity != expected or orchestration_identity != expected:
            raise ValueError("Mixed DAG-run overview legs escaped their path identities")
        result = self
        return result
