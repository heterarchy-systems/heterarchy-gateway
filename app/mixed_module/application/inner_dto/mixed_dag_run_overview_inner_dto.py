"""Immutable DTO for the Mixed DAG-run overview projection."""

from dataclasses import dataclass
from uuid import UUID

from app.forge.application.inner_dto.forge_envelope_dto import (
    ForgeCommandSuccessEnvelopeDto,
)
from app.forge.application.inner_dto.types.forge_dag_run_types import (
    ForgeDagRunSettlementGetResponseDict,
)
from app.mixed_module.application.inner_dto.types.mixed_dag_run_overview_types import (
    MixedDagRunOverviewDict,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    DagRunInspectionResponseDict,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class MixedDagRunOverviewInnerDto:
    """Validated Forge and Orchestration projections for a requested DAG run."""

    workspace_id: UUID
    dag_run_id: UUID
    forge: ForgeCommandSuccessEnvelopeDto[ForgeDagRunSettlementGetResponseDict]
    orchestration: DagRunInspectionResponseDict
    matches_filter: bool

    def to_dict(self) -> MixedDagRunOverviewDict:
        """Serialize both source projections with caller path identities.

        Args:
            None.
        Return:
            Complete typed Mixed DAG-run overview response.
        """
        result = MixedDagRunOverviewDict(
            workspaceId=self.workspace_id,
            dagRunId=self.dag_run_id,
            forge=self.forge.to_dict(),
            orchestration=self.orchestration,
        )
        return result
