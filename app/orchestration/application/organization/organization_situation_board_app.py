"""Source-preserving application for B7 workspace Situation Board and G7 project read."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue, ValidationError

from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_situation_board_inner_dto import (
    BackendSituationBoardItemDto,
    BackendSituationBoardUpcomingItemDto,
    DagRunDrillDownDto,
    DecisionInboxDrillDownDto,
    DiscussionDrillDownDto,
    GovernanceDrillDownDto,
    MissionDrillDownDto,
    ScheduleDrillDownDto,
    SituationBoardBucketCountsDto,
    SituationBoardDrillDownDto,
    WorkspaceSituationBoardResponseDto,
)
from app.orchestration.application.inner_dto.types.orchestration_outcome_types import (
    OrchestrationBackendErrorDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_situation_board_types import (
    ProjectSituationBoardResponseDict,
    WorkspaceSituationBoardResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.application.organization.organization_situation_board_projection import (
    load_project_board_snapshot,
    merge_project_situation_board,
)
from app.orchestration.schema.organization.orchestration_situation_board_schema import (
    BackendSituationBoardItemSchema,
    BackendSituationBoardUpcomingItemSchema,
    ProjectSituationBoardResponse,
    SituationBoardDrillDownSchema,
    WorkspaceSituationBoardResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.situation_board_enums import (
    BackendSituationBoardItemKindEnum,
    BackendSituationBoardUpcomingKindEnum,
    SituationBoardBucketEnum,
    SituationBoardDrillDownTargetEnum,
    SituationBoardWaitReasonEnum,
)

_WORKSPACES_PATH = "/internal/v1/workspaces"


def _require_drill_down_uuid(*, value: UUID | None, label: str) -> UUID:
    """Require a non-null UUID on a validated drill-down variant."""
    if value is None:
        raise ValueError(f"{label} is required for this Situation Board drill-down target")
    return value


def _require_drill_down_str(*, value: str | None, label: str) -> str:
    """Require a non-null identifier string on a validated drill-down variant."""
    if value is None:
        raise ValueError(f"{label} is required for this Situation Board drill-down target")
    return value


def _to_drill_down_dto(*, drill_down: SituationBoardDrillDownSchema) -> SituationBoardDrillDownDto:
    """Convert one validated drill-down schema into its closed target-specific DTO variant."""
    match SituationBoardDrillDownTargetEnum(drill_down.target):
        case SituationBoardDrillDownTargetEnum.DAG_RUN:
            result: SituationBoardDrillDownDto = DagRunDrillDownDto(
                dag_run_id=_require_drill_down_uuid(
                    value=drill_down.dag_run_id, label="drillDown.dagRunId"
                ),
                organization_id=drill_down.organization_id,
                team_id=drill_down.team_id,
            )
        case SituationBoardDrillDownTargetEnum.GOVERNANCE:
            result = GovernanceDrillDownDto(
                organization_id=_require_drill_down_uuid(
                    value=drill_down.organization_id, label="drillDown.organizationId"
                ),
                team_id=drill_down.team_id,
                decision_id=drill_down.decision_id,
            )
        case SituationBoardDrillDownTargetEnum.DECISION_INBOX:
            result = DecisionInboxDrillDownDto(
                organization_id=_require_drill_down_uuid(
                    value=drill_down.organization_id, label="drillDown.organizationId"
                ),
                decision_id=_require_drill_down_uuid(
                    value=drill_down.decision_id, label="drillDown.decisionId"
                ),
                team_id=drill_down.team_id,
            )
        case SituationBoardDrillDownTargetEnum.MISSION:
            result = MissionDrillDownDto(
                organization_id=_require_drill_down_uuid(
                    value=drill_down.organization_id, label="drillDown.organizationId"
                ),
                team_id=_require_drill_down_uuid(
                    value=drill_down.team_id, label="drillDown.teamId"
                ),
                mission_id=_require_drill_down_uuid(
                    value=drill_down.mission_id, label="drillDown.missionId"
                ),
            )
        case SituationBoardDrillDownTargetEnum.DISCUSSION:
            result = DiscussionDrillDownDto(
                discussion_session_id=_require_drill_down_str(
                    value=drill_down.discussion_session_id, label="drillDown.discussionSessionId"
                ),
                organization_id=drill_down.organization_id,
                team_id=drill_down.team_id,
            )
        case SituationBoardDrillDownTargetEnum.SCHEDULE:
            result = ScheduleDrillDownDto(
                schedule_id=_require_drill_down_str(
                    value=drill_down.schedule_id, label="drillDown.scheduleId"
                ),
                organization_id=drill_down.organization_id,
                team_id=drill_down.team_id,
            )
    return result


def _to_backend_item_dto(*, item: BackendSituationBoardItemSchema) -> BackendSituationBoardItemDto:
    """Convert one validated B7 item schema into its immutable DTO."""
    return BackendSituationBoardItemDto(
        item_id=item.item_id,
        kind=BackendSituationBoardItemKindEnum(item.kind),
        bucket=SituationBoardBucketEnum(item.bucket),
        wait_reason=SituationBoardWaitReasonEnum(item.wait_reason),
        title=item.title,
        state_label=item.state_label,
        status_detail=item.status_detail,
        team_id=item.team_id,
        team_name=item.team_name,
        organization_id=item.organization_id,
        subject_id=item.subject_id,
        artifact_hint=item.artifact_hint,
        started_at_ms=item.started_at_ms,
        waiting_owner_since_ms=item.waiting_owner_since_ms,
        last_activity_at_ms=item.last_activity_at_ms,
        next_deadline_at_ms=item.next_deadline_at_ms,
        drill_down=_to_drill_down_dto(drill_down=item.drill_down),
    )


def _to_backend_upcoming_dto(
    *,
    event: BackendSituationBoardUpcomingItemSchema,
) -> BackendSituationBoardUpcomingItemDto:
    """Convert one validated B7 upcoming item schema into its immutable DTO."""
    return BackendSituationBoardUpcomingItemDto(
        event_id=event.event_id,
        kind=BackendSituationBoardUpcomingKindEnum(event.kind),
        title=event.title,
        due_at_ms=event.due_at_ms,
        team_id=event.team_id,
        team_name=event.team_name,
        item_id=event.item_id,
    )


def _parse_workspace_situation_board(
    payload: JsonValue,
    *,
    workspace_id: UUID,
) -> WorkspaceSituationBoardResponseDict:
    """Validate and convert a raw B7 JSON response payload into typed wire dicts."""
    schema = WorkspaceSituationBoardResponse.model_validate(payload)
    if schema.workspace_id != workspace_id:
        raise ValueError("Workspace situation board read answered a different workspace")
    counts = SituationBoardBucketCountsDto(
        needs_owner=schema.counts.needs_owner,
        ready_for_review=schema.counts.ready_for_review,
        in_progress=schema.counts.in_progress,
        blocked=schema.counts.blocked,
        completed=schema.counts.completed,
    )
    return WorkspaceSituationBoardResponseDto(
        workspace_id=schema.workspace_id,
        organization_id=schema.organization_id,
        organization_name=schema.organization_name,
        generated_at_ms=schema.generated_at_ms,
        counts=counts,
        items=tuple(_to_backend_item_dto(item=item) for item in schema.items),
        upcoming=tuple(_to_backend_upcoming_dto(event=event) for event in schema.upcoming),
    ).to_dict()


class OrganizationSituationBoardApplication:
    """Forward the B7 workspace Situation Board read to Orchestration."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            calling: Request-scoped caller carrying upstream authorization.
        Return:
            None.
        """
        self._calling = calling

    async def fetch_workspace_situation_board(
        self,
        *,
        workspace_id: UUID,
    ) -> OrchestrationOutcomeDto[WorkspaceSituationBoardResponseDict]:
        """Read the workspace Situation Board snapshot from Orchestration B7 once.

        Args:
            workspace_id: Canonical Orchestration workspace UUID.
        Return:
            Original source HTTP status and typed B7 board response or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"{_WORKSPACES_PATH}/{workspace_id}/situation-board",
            parse_result=partial(_parse_workspace_situation_board, workspace_id=workspace_id),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result


async def read_project_situation_board(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    project_id: str,
) -> OrchestrationOutcomeDto[ProjectSituationBoardResponseDict]:
    """Read the G7 project Situation Board merging Orchestration B7 and Console schedules.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Request-scoped Orchestration caller.
        project_id: Exact Console project identifier.
    Return:
        404 PROJECT_NOT_FOUND, upstream error passthrough, or validated 200 G7 response.
    """
    snapshot = await load_project_board_snapshot(database=database, project_id=project_id)
    if snapshot is None:
        return OrchestrationOutcomeDto[ProjectSituationBoardResponseDict](
            status_code=status.HTTP_404_NOT_FOUND,
            body_kind=UpstreamReplyKind.ERROR,
            response=OrchestrationBackendErrorDict(
                code="PROJECT_NOT_FOUND",
                message=f"Console project '{project_id}' was not found",
                retryable=False,
            ),
        )

    outcome = await OrganizationSituationBoardApplication(
        calling=orchestration_calling
    ).fetch_workspace_situation_board(workspace_id=snapshot.workspace_uuid)
    read = outcome.response
    if "workspaceId" not in read:
        return OrchestrationOutcomeDto[ProjectSituationBoardResponseDict](
            status_code=outcome.status_code,
            body_kind=outcome.body_kind,
            response=read,
        )

    merged = merge_project_situation_board(snapshot=snapshot, workspace_board=read)
    try:
        ProjectSituationBoardResponse.model_validate(merged)
    except (ValidationError, ValueError) as error:
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="orchestration_invalid_payload",
            message="Merged project situation board failed contract validation",
            retryable=False,
            workspace_id=snapshot.workspace_uuid,
        ) from error

    return OrchestrationOutcomeDto[ProjectSituationBoardResponseDict](
        status_code=outcome.status_code,
        body_kind=outcome.body_kind,
        response=merged,
    )
