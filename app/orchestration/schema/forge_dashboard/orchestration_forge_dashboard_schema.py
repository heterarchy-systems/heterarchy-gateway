"""Strict read contracts for the Forge CEO dashboard."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator, ConfigDict, Field

from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.types.autonomy_types import UnixTimestampMs, UnsignedRevision
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.forge_dashboard_enums import (
    CanonicalDagStatusEnum,
    DashboardDagNodeStatusEnum,
    DashboardDagSourceStateEnum,
    ForgeGoalStatusKindEnum,
    ForgeGoalVerificationKindEnum,
)
from app.shared.types.wire_scalar_types import WireUUID, parse_wire_enum

type ForgeGoalStatusKind = Annotated[
    ForgeGoalStatusKindEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeGoalStatusKindEnum)),
]
type ForgeGoalVerificationKind = Annotated[
    ForgeGoalVerificationKindEnum,
    BeforeValidator(partial(parse_wire_enum, ForgeGoalVerificationKindEnum)),
]
type DashboardDagNodeStatus = Annotated[
    DashboardDagNodeStatusEnum,
    BeforeValidator(partial(parse_wire_enum, DashboardDagNodeStatusEnum)),
]
type CanonicalDagStatus = Annotated[
    CanonicalDagStatusEnum,
    BeforeValidator(partial(parse_wire_enum, CanonicalDagStatusEnum)),
]
type DashboardDagSourceState = Annotated[
    DashboardDagSourceStateEnum,
    BeforeValidator(partial(parse_wire_enum, DashboardDagSourceStateEnum)),
]


class ForgeDashboardSourceResponse(StrictSchemaModel):
    """Keep the known source projection stable as Orchestration adds fields."""

    model_config = ConfigDict(extra="ignore")


class ForgeGoalStatusSchema(ForgeDashboardSourceResponse):
    """One Forge Goal lifecycle status."""

    kind: Annotated[
        ForgeGoalStatusKind,
        Field(description="Goal lifecycle state."),
    ]
    reason: Annotated[str | None, Field(description="Optional status explanation.")]


class ForgeGoalVerificationSchema(ForgeDashboardSourceResponse):
    """One verification requirement attached to a Forge Goal."""

    kind: Annotated[
        ForgeGoalVerificationKind,
        Field(description="Closed verification requirement kind."),
    ]
    description: Annotated[str, Field(description="Verification requirement text.")]


class ForgeGoalSchema(ForgeDashboardSourceResponse):
    """One authoritative Goal choice returned by Orchestration."""

    goal_id: Annotated[WireUUID, Field(description="Goal identity.", alias="goalId")]
    workspace_id: Annotated[WireUUID, Field(description="Workspace identity.", alias="workspaceId")]
    revision: Annotated[UnsignedRevision, Field(description="Goal revision.")]
    status: Annotated[ForgeGoalStatusSchema, Field(description="Current Goal status.")]
    objective: Annotated[str, Field(description="Goal objective.")]
    success_criteria: Annotated[
        list[str], Field(description="Goal success criteria.", alias="successCriteria")
    ]
    constraints: Annotated[list[str], Field(description="Goal constraints.")]
    out_of_scope: Annotated[list[str], Field(description="Goal exclusions.", alias="outOfScope")]
    verification_requirements: Annotated[
        list[ForgeGoalVerificationSchema],
        Field(description="Goal verification requirements.", alias="verificationRequirements"),
    ]
    stop_conditions: Annotated[
        list[str], Field(description="Goal stop conditions.", alias="stopConditions")
    ]
    created_at_ms: Annotated[
        UnixTimestampMs, Field(description="Goal creation time.", alias="createdAtMs")
    ]
    updated_at_ms: Annotated[
        UnixTimestampMs, Field(description="Last Goal update time.", alias="updatedAtMs")
    ]


class ForgeGoalListRequest(StrictSchemaModel):
    """Select Goals for one exact Workspace Activity."""

    scope: Annotated[WorkspaceQueryScopeSchema, Field(description="Forge Workspace scope.")]
    session_id: Annotated[
        WireUUID | None,
        Field(description="Optional Orchestration session selector.", alias="sessionId"),
    ]
    activity_id: Annotated[WireUUID, Field(description="Activity identity.", alias="activityId")]
    limit: Annotated[int, Field(description="Maximum Goal count.", ge=1, le=100)]


class ForgeGoalListResponse(ForgeDashboardSourceResponse):
    """Bounded Goal choices from the selected Activity."""

    goals: Annotated[list[ForgeGoalSchema], Field(description="Authoritative Goal choices.")]


class ForgeDagProgressRequest(StrictSchemaModel):
    """Select one exact Activity and Goal for its DAG progress read."""

    scope: Annotated[WorkspaceQueryScopeSchema, Field(description="Forge Workspace scope.")]
    session_id: Annotated[
        WireUUID | None,
        Field(description="Optional Orchestration session selector.", alias="sessionId"),
    ]
    activity_id: Annotated[WireUUID, Field(description="Activity identity.", alias="activityId")]
    goal_id: Annotated[WireUUID, Field(description="Goal identity.", alias="goalId")]


class ForgeDagProgressNodeSchema(ForgeDashboardSourceResponse):
    """Observed status for one canonical DAG node."""

    node_id: Annotated[WireUUID, Field(description="DAG node identity.", alias="nodeId")]
    title: Annotated[str, Field(description="DAG node title.")]
    node_revision: Annotated[
        UnsignedRevision, Field(description="Observed node revision.", alias="nodeRevision")
    ]
    status: Annotated[
        DashboardDagNodeStatus,
        Field(description="Observed node status."),
    ]


class ForgeDagProgressCountsSchema(ForgeDashboardSourceResponse):
    """Counts grouped by observed node status."""

    pending: Annotated[int, Field(description="Pending node count.", ge=0)]
    running: Annotated[int, Field(description="Running node count.", ge=0)]
    stopped: Annotated[int, Field(description="Stopped node count.", ge=0)]
    verified: Annotated[int, Field(description="Verified node count.", ge=0)]
    failed: Annotated[int, Field(description="Failed node count.", ge=0)]
    unknown: Annotated[int, Field(description="Unknown node count.", ge=0)]


class ForgeDagCanonicalStatusSchema(ForgeDashboardSourceResponse):
    """Canonical settlement state, distinct from process exit status."""

    status: Annotated[
        CanonicalDagStatus,
        Field(description="Canonical DAG settlement state."),
    ]


class ForgeDagProgressResponse(ForgeDashboardSourceResponse):
    """Identity-bound DAG progress and separately reported settlement state."""

    workspace_id: Annotated[WireUUID, Field(description="Workspace identity.", alias="workspaceId")]
    activity_id: Annotated[WireUUID, Field(description="Activity identity.", alias="activityId")]
    goal_id: Annotated[WireUUID, Field(description="Goal identity.", alias="goalId")]
    goal_revision: Annotated[
        UnsignedRevision | None,
        Field(description="Observed Goal revision, when available.", alias="goalRevision"),
    ]
    dag_revision: Annotated[
        UnsignedRevision | None,
        Field(description="Observed DAG revision, when available.", alias="dagRevision"),
    ]
    revision_id: Annotated[
        str | None, Field(description="Observed DAG revision identity.", alias="revisionId")
    ]
    source_state: Annotated[
        DashboardDagSourceState,
        Field(
            description="Freshness of the exact Orchestration observation.",
            alias="sourceState",
        ),
    ]
    nodes: Annotated[list[ForgeDagProgressNodeSchema], Field(description="Observed DAG nodes.")]
    counts: Annotated[ForgeDagProgressCountsSchema, Field(description="Node status counts.")]
    canonical: Annotated[
        ForgeDagCanonicalStatusSchema,
        Field(description="Canonical DAG settlement status."),
    ]
