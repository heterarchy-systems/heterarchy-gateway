"""Source-preserving applications for Orchestration Leadership reads and operator recovery."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_leadership_inner_dto import (
    ElectionSummaryDto,
    LeadershipReceiptDto,
    LeadershipSummaryDto,
    LeadershipViewResponseDto,
    OperatorLeadershipMutationResponseDto,
    OperatorLeadershipScopeCommandDto,
    ReviewHistoryDto,
    ReviewHistoryEntryDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_leadership_types import (
    LeadershipViewResponseDict,
    OperatorLeadershipMutationResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.organization.orchestration_leadership_schema import (
    LeadershipSummarySchema,
    LeadershipViewResponse,
    OperatorLeadershipMutationResponse,
    OperatorLeadershipScopeRequest,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.filter_module.organization_filter import LeadershipViewFilter
from app.shared.ingredient_element.orchestration.organization_enums import (
    ElectionStateEnum,
    LeadershipReviewPhaseEnum,
    LeadershipStateEnum,
)


def _to_scope_dto(scope: WorkspaceQueryScopeSchema) -> WorkspaceQueryScopeDto:
    result = WorkspaceQueryScopeDto(
        workspace_id=scope.workspace_id,
        location_id=scope.location_id,
        location_revision=scope.location_revision,
        workspace_revision=scope.workspace_revision,
        locator=scope.locator,
    )
    return result


def _to_leadership_summary_dto(
    leadership: LeadershipSummarySchema,
    *,
    expected_workspace_id: UUID,
    expected_activity_id: UUID | None,
    expected_team_id: UUID | None,
) -> LeadershipSummaryDto:
    if (
        leadership.workspace_id != expected_workspace_id
        or leadership.activity_id != expected_activity_id
        or leadership.team_id != expected_team_id
    ):
        raise ValueError("Leadership projection escaped its requested scope")
    election_schema = leadership.current_election
    election = (
        ElectionSummaryDto(
            election_id=election_schema.election_id,
            state=ElectionStateEnum(election_schema.state),
            ballot_deadline_ms=election_schema.ballot_deadline_ms,
            deadline_passed=election_schema.deadline_passed,
            electorate_size=election_schema.electorate_size,
            cast_yes=election_schema.cast_yes,
            cast_no=election_schema.cast_no,
            cast_abstain=election_schema.cast_abstain,
        )
        if election_schema is not None
        else None
    )
    result = LeadershipSummaryDto(
        workspace_id=leadership.workspace_id,
        activity_id=leadership.activity_id,
        team_id=leadership.team_id,
        state=LeadershipStateEnum(leadership.state),
        leadership_revision=leadership.leadership_revision,
        leader_participation_id=leadership.leader_participation_id,
        leader_profile_id=leadership.leader_profile_id,
        leader_participant_id=leadership.leader_participant_id,
        leader_display_name=leadership.leader_display_name,
        stabilization_until_ms=leadership.stabilization_until_ms,
        updated_at_ms=leadership.updated_at_ms,
        current_election=election,
    )
    return result


def _parse_leadership_view(
    payload: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_activity_id: UUID | None,
    expected_team_id: UUID | None,
) -> LeadershipViewResponseDict:
    schema = LeadershipViewResponse.model_validate(payload)
    leadership = (
        _to_leadership_summary_dto(
            leadership=schema.leadership,
            expected_workspace_id=expected_workspace_id,
            expected_activity_id=expected_activity_id,
            expected_team_id=expected_team_id,
        )
        if schema.leadership is not None
        else None
    )
    entries = tuple(
        ReviewHistoryEntryDto(
            request_id=entry.request_id,
            election_id=entry.election_id,
            created_at_ms=entry.created_at_ms,
            reason_preview=entry.reason_preview,
            phase=LeadershipReviewPhaseEnum(entry.phase),
        )
        for entry in schema.review_history.entries
    )
    history = ReviewHistoryDto(
        entries=entries,
        next_cursor=schema.review_history.next_cursor,
    )
    result = LeadershipViewResponseDto(
        leadership=leadership,
        review_history=history,
    ).to_dict()
    return result


def _parse_operator_leadership_mutation(
    payload: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_activity_id: UUID | None,
    expected_team_id: UUID | None,
) -> OperatorLeadershipMutationResponseDict:
    schema = OperatorLeadershipMutationResponse.model_validate(payload)
    record_schema = schema.record
    if (
        record_schema.workspace_id != expected_workspace_id
        or record_schema.activity_id != expected_activity_id
        or record_schema.team_id != expected_team_id
    ):
        raise ValueError("Leadership mutation receipt escaped its requested scope")
    record = LeadershipReceiptDto(
        workspace_id=record_schema.workspace_id,
        activity_id=record_schema.activity_id,
        team_id=record_schema.team_id,
        state=LeadershipStateEnum(record_schema.state),
        leader_participant_id=record_schema.leader_participant_id,
        leadership_revision=record_schema.leadership_revision,
        stabilization_until_ms=record_schema.stabilization_until_ms,
        updated_at_ms=record_schema.updated_at_ms,
    )
    leadership = (
        _to_leadership_summary_dto(
            leadership=schema.leadership,
            expected_workspace_id=expected_workspace_id,
            expected_activity_id=expected_activity_id,
            expected_team_id=expected_team_id,
        )
        if schema.leadership is not None
        else None
    )
    result = OperatorLeadershipMutationResponseDto(
        record=record,
        leadership=leadership,
    ).to_dict()
    return result


def _build_operator_command(
    *,
    workspace_id: UUID,
    request: OperatorLeadershipScopeRequest,
) -> OperatorLeadershipScopeCommandDto:
    if request.scope is not None and (
        request.scope.workspace_id != workspace_id or request.scope.location_id.int == 0
    ):
        raise OrchestrationExcept(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="orchestration_invalid_request",
            message="Leadership command scope does not match the Workspace path",
            retryable=False,
            workspace_id=workspace_id,
        )
    scope_dto = _to_scope_dto(scope=request.scope) if request.scope is not None else None
    result = OperatorLeadershipScopeCommandDto(
        scope=scope_dto,
        activity_id=request.activity_id,
        team_id=request.team_id,
        expected_leadership_revision=request.expected_leadership_revision,
    )
    return result


class OrganizationLeadershipApplication:
    """Coordinate Leadership view reads and operator failover or vacate transitions."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            calling: Request-scoped caller carrying upstream authorization and session headers.
        Return:
            None.
        """
        self._calling = calling

    async def fetch_leadership(
        self,
        *,
        workspace_id: UUID,
        filters: LeadershipViewFilter,
    ) -> OrchestrationOutcomeDto[LeadershipViewResponseDict]:
        """Read one scoped Leadership projection and bounded review history page.

        Args:
            workspace_id: Canonical Workspace UUID from the public route.
            filters: Validated optional scope and review-history query filters.
        Return:
            Original source HTTP status and typed Leadership view or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=f"/internal/v1/workspaces/{workspace_id}/leadership",
            parse_result=partial(
                _parse_leadership_view,
                expected_workspace_id=workspace_id,
                expected_activity_id=filters.activity_id,
                expected_team_id=filters.team_id,
            ),
            params=filters.to_query_params(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result

    async def failover_leadership(
        self,
        *,
        workspace_id: UUID,
        request: OperatorLeadershipScopeRequest,
    ) -> OrchestrationOutcomeDto[OperatorLeadershipMutationResponseDict]:
        """Transition one Leadership scope into FailoverRequired under operator authority.

        Args:
            workspace_id: Canonical Workspace UUID from the public route.
            request: Strictly validated operator Leadership transition command.
        Return:
            Original source HTTP status and Leadership mutation receipt or backend error.
        """
        command = _build_operator_command(workspace_id=workspace_id, request=request)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"/internal/v1/workspaces/{workspace_id}/leadership/failover",
            parse_result=partial(
                _parse_operator_leadership_mutation,
                expected_workspace_id=workspace_id,
                expected_activity_id=request.activity_id,
                expected_team_id=request.team_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result

    async def vacate_leadership(
        self,
        *,
        workspace_id: UUID,
        request: OperatorLeadershipScopeRequest,
    ) -> OrchestrationOutcomeDto[OperatorLeadershipMutationResponseDict]:
        """Transition one FailoverRequired Leadership scope to Vacant under operator authority.

        Args:
            workspace_id: Canonical Workspace UUID from the public route.
            request: Strictly validated operator Leadership transition command.
        Return:
            Original source HTTP status and Leadership mutation receipt or backend error.
        """
        command = _build_operator_command(workspace_id=workspace_id, request=request)
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=f"/internal/v1/workspaces/{workspace_id}/leadership/vacate",
            parse_result=partial(
                _parse_operator_leadership_mutation,
                expected_workspace_id=workspace_id,
                expected_activity_id=request.activity_id,
                expected_team_id=request.team_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
        )
        return result
