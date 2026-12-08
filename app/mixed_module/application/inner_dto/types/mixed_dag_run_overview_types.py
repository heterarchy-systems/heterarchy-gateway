"""Closed wire dictionaries owned by the corresponding internal DTOs."""

from uuid import UUID

from typing_extensions import TypedDict

from app.forge.application.inner_dto.types.forge_dag_run_types import (
    ForgeDagRunSettlementGetResponseDict,
)
from app.forge.application.inner_dto.types.forge_envelope_types import (
    ForgeSuccessEnvelopeDict,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    DagRunInspectionResponseDict,
)


class MixedDagRunOverviewDict(TypedDict, total=True, closed=True):
    """Complete JSON response for the Mixed DAG-run overview."""

    workspaceId: UUID
    dagRunId: UUID
    forge: ForgeSuccessEnvelopeDict[ForgeDagRunSettlementGetResponseDict]
    orchestration: DagRunInspectionResponseDict
