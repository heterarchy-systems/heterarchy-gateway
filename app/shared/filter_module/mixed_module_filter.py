"""Strict caller context and observation filters for Mixed DAG-run overview."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from pydantic import Field

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.forge.forge_enums import SettlementJournalStateEnum
from app.shared.ingredient_element.gateway.mixed_enums import (
    MixedOverviewQueryKeyEnum,
    WorkspaceSkillsQueryKeyEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import DagRunStateEnum
from app.shared.types.wire_scalar_types import INT64_MAX, INT64_MIN, WireUUID


@dataclass(frozen=True, slots=True, kw_only=True)
class _DagRunOverviewObservation:
    run_state: DagRunStateEnum
    has_applied_settlement: bool


def _matches_run_state(criterion: str, observation: _DagRunOverviewObservation) -> bool:
    result = criterion == observation.run_state.value
    return result


def _matches_settled_only(criterion: str, observation: _DagRunOverviewObservation) -> bool:
    result = criterion == "false" or observation.has_applied_settlement
    return result


_OVERVIEW_PREDICATES: dict[str, Callable[[str, _DagRunOverviewObservation], bool]] = {
    MixedOverviewQueryKeyEnum.RUN_STATE.value: _matches_run_state,
    MixedOverviewQueryKeyEnum.SETTLED_ONLY.value: _matches_settled_only,
}


class MixedDagRunOverviewFilter(BaseFilter):
    """Bind caller-supplied Forge scope and optional DAG-run observations."""

    forge_request_id: Annotated[
        WireUUID,
        Field(
            description="Caller-supplied Forge settlement lookup request identity.",
            alias=MixedOverviewQueryKeyEnum.FORGE_REQUEST_ID.value,
        ),
    ]
    workspace_revision: Annotated[
        int,
        Field(
            description="Caller-observed Forge Workspace revision.",
            ge=INT64_MIN,
            le=INT64_MAX,
            alias=MixedOverviewQueryKeyEnum.WORKSPACE_REVISION.value,
        ),
    ]
    location_id: Annotated[
        WireUUID,
        Field(
            description="Caller-supplied Forge Location identity.",
            alias=MixedOverviewQueryKeyEnum.LOCATION_ID.value,
        ),
    ]
    expected_revision: Annotated[
        int,
        Field(
            description="Caller-observed Forge Location revision.",
            ge=INT64_MIN,
            le=INT64_MAX,
            alias=MixedOverviewQueryKeyEnum.EXPECTED_REVISION.value,
        ),
    ]
    relative_root: Annotated[
        str,
        Field(description="Caller-supplied relative Forge Workspace root."),
    ]
    run_state: Annotated[
        DagRunStateEnum | None,
        Field(
            description="Optional canonical Orchestration run-state observation.",
            alias=MixedOverviewQueryKeyEnum.RUN_STATE.value,
        ),
    ] = None
    settled_only: Annotated[
        bool | None,
        Field(
            description="When true, require an applied Forge settlement receipt.",
            alias=MixedOverviewQueryKeyEnum.SETTLED_ONLY.value,
        ),
    ] = None

    def matches_observation(
        self,
        run_state: DagRunStateEnum,
        settlement_state: SettlementJournalStateEnum | None,
    ) -> bool:
        """Match only explicitly requested state observations.

        Args:
            run_state: Canonical state returned by Orchestration.
            settlement_state: Forge receipt state, when a receipt exists.
        Return:
            Whether all configured observation filters match.
        """
        observation = _DagRunOverviewObservation(
            run_state=run_state,
            has_applied_settlement=settlement_state == SettlementJournalStateEnum.APPLIED,
        )
        active_criteria = {
            key: value
            for key, value in self.to_query_params().items()
            if key in _OVERVIEW_PREDICATES
        }
        result = all(
            _OVERVIEW_PREDICATES[key](value, observation) for key, value in active_criteria.items()
        )
        return result


class MixedWorkspaceSkillsFilter(BaseFilter):
    """Optional Workspace selector for reading workspace-local and global skills."""

    workspace_id: Annotated[
        WireUUID | None,
        Field(
            alias=WorkspaceSkillsQueryKeyEnum.WORKSPACE_ID.value,
            description="Optional Forge Workspace UUID used to resolve project-local skills.",
        ),
    ] = None
