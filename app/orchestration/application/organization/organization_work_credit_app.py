"""Source-preserving application for Orchestration WorkCredit score snapshots."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_work_credit_inner_dto import (
    WorkCreditScoreSnapshotDto,
    WorkCreditSubjectScoreDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_work_credit_types import (
    WorkCreditScoreSnapshotResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.schema.organization.orchestration_work_credit_schema import (
    WorkCreditScoreSnapshotResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.organization_filter import (
    WorkCreditScoresFilter,
    WorkCreditTeamScoresFilter,
)
from app.shared.ingredient_element.orchestration.organization_enums import (
    WorkCreditSubjectKindEnum,
)


def _parse_work_credit_snapshot(
    payload: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_team_id: UUID | None,
) -> WorkCreditScoreSnapshotResponseDict:
    schema = WorkCreditScoreSnapshotResponse.model_validate(payload)
    if schema.workspace_id != expected_workspace_id or schema.team_id != expected_team_id:
        raise ValueError("WorkCredit score snapshot escaped its requested Workspace or Team scope")
    per_subject = tuple(
        WorkCreditSubjectScoreDto(
            kind=WorkCreditSubjectKindEnum(item.kind),
            subject_id=item.subject_id,
            profile_id=item.profile_id,
            source_participant_count=item.source_participant_count,
            total_credits=item.total_credits,
            entry_count=item.entry_count,
        )
        for item in schema.per_subject
    )
    result = WorkCreditScoreSnapshotDto(
        workspace_id=schema.workspace_id,
        team_id=schema.team_id,
        window_ms=schema.window_ms,
        per_subject=per_subject,
        total_credits=schema.total_credits,
        subject_arithmetic_mean=schema.subject_arithmetic_mean,
        subject_mean_remainder_numerator=schema.subject_mean_remainder_numerator,
        mean_subject_count=schema.mean_subject_count,
        subject_total_credits=schema.subject_total_credits,
        unattributed_count=schema.unattributed_count,
        fulfillment_completed=schema.fulfillment_completed,
        fulfillment_evaluated=schema.fulfillment_evaluated,
    ).to_dict()
    return result


class OrganizationWorkCreditApplication:
    """Coordinate read-only Workspace and Team WorkCredit score snapshots."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            calling: Request-scoped caller carrying upstream authorization and session headers.
        Return:
            None.
        """
        self._calling = calling

    async def fetch_workspace_scores(
        self,
        *,
        workspace_id: UUID,
        filters: WorkCreditScoresFilter,
    ) -> OrchestrationOutcomeDto[WorkCreditScoreSnapshotResponseDict]:
        """Read the Workspace-wide WorkCredit score snapshot.

        Args:
            workspace_id: Canonical Workspace UUID from the public route.
            filters: Validated optional observation clock query filter.
        Return:
            Original source HTTP status and typed WorkCredit snapshot or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"/internal/v1/workspaces/{workspace_id}/work-credits/scores",
            parse_result=partial(
                _parse_work_credit_snapshot,
                expected_workspace_id=workspace_id,
                expected_team_id=None,
            ),
            params=filters.to_query_params(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result

    async def fetch_team_scores(
        self,
        *,
        workspace_id: UUID,
        filters: WorkCreditTeamScoresFilter,
    ) -> OrchestrationOutcomeDto[WorkCreditScoreSnapshotResponseDict]:
        """Read the Team-scoped WorkCredit score snapshot.

        Args:
            workspace_id: Canonical Workspace UUID from the public route.
            filters: Validated required Team UUID and optional observation clock query filter.
        Return:
            Original source HTTP status and typed WorkCredit snapshot or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"/internal/v1/workspaces/{workspace_id}/work-credits/team-scores",
            parse_result=partial(
                _parse_work_credit_snapshot,
                expected_workspace_id=workspace_id,
                expected_team_id=filters.team_id,
            ),
            params=filters.to_query_params(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result
