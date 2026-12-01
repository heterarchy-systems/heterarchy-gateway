"""Exact-key Orchestration Autonomy query filters."""

from typing import Annotated

from pydantic import Field

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.orchestration.autonomy_enums import (
    ExecutionSnapshotQueryFieldEnum,
    SnapshotOutputQueryFieldEnum,
)
from app.shared.types.wire_scalar_types import INT64_MAX, UINT32_MAX, UINT64_MAX, WireUUID


class ExecutionSnapshotFilter(BaseFilter):
    """Select one execution snapshot by its complete attempt key."""

    goal_id: Annotated[
        WireUUID,
        Field(
            description="Goal identity for the exact execution attempt.",
            alias=ExecutionSnapshotQueryFieldEnum.GOAL_ID.value,
        ),
    ]
    dag_revision: Annotated[
        int,
        Field(
            description="Positive DAG revision for the exact attempt.",
            ge=1,
            le=INT64_MAX,
            alias=ExecutionSnapshotQueryFieldEnum.DAG_REVISION.value,
        ),
    ]
    node_id: Annotated[
        WireUUID,
        Field(
            description="Node identity for the exact execution attempt.",
            alias=ExecutionSnapshotQueryFieldEnum.NODE_ID.value,
        ),
    ]
    assignment_id: Annotated[
        WireUUID,
        Field(
            description="Assignment identity for the exact attempt.",
            alias=ExecutionSnapshotQueryFieldEnum.ASSIGNMENT_ID.value,
        ),
    ]
    attempt: Annotated[
        int,
        Field(
            alias=ExecutionSnapshotQueryFieldEnum.ATTEMPT.value,
            description="Zero-based execution attempt number.",
            ge=0,
            le=UINT32_MAX,
        ),
    ]


class DagSettlementGovernanceFilter(BaseFilter):
    """Select one durable settlement governance link by its exact key."""

    goal_id: Annotated[
        WireUUID,
        Field(description="Settled Goal identity.", alias="goalId"),
    ]
    dag_revision: Annotated[
        int,
        Field(
            description="Positive settled DAG revision.",
            ge=1,
            le=INT64_MAX,
            alias="dagRevision",
        ),
    ]


class ExecutionSnapshotOutputStreamFilter(ExecutionSnapshotFilter):
    """Select one verified execution snapshot attempt and its catch-up byte offset."""

    from_offset: Annotated[
        int,
        Field(
            alias=SnapshotOutputQueryFieldEnum.FROM_OFFSET.value,
            description="Non-negative starting byte offset for buffered catch-up output.",
            ge=0,
            le=UINT64_MAX,
        ),
    ] = 0

    def attempt_filter(self) -> ExecutionSnapshotFilter:
        """Build the upstream 5-field attempt filter without Gateway stream offset.

        Args:
            None.
        Return:
            Strict ExecutionSnapshotFilter matching the Orchestration query contract.
        """
        result = ExecutionSnapshotFilter(
            goalId=self.goal_id,
            dagRevision=self.dag_revision,
            nodeId=self.node_id,
            assignmentId=self.assignment_id,
            attempt=self.attempt,
        )
        return result
