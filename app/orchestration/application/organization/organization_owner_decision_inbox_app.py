"""Source-preserving application for B6 open owner decisions and G6 global Inbox join."""

from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.console.application.hub.console_project_organization_app import (
    ConsoleProjectInboxEntryDto,
    load_project_inbox_entries,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_owner_decision_inbox_inner_dto import (
    OpenOwnerDecisionItemDto,
    OpenOwnerDecisionsResponseDto,
    ProjectOpenDecisionCountDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_owner_decision_inbox_types import (
    GatewayOpenOwnerDecisionItemDict,
    OpenOwnerDecisionItemDict,
    OpenOwnerDecisionsResponseDict,
    OwnerDecisionInboxResponseDict,
    ProjectOpenDecisionCountDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.application.organization.organization_governance_app import (
    to_owner_decision_dto,
)
from app.orchestration.application.organization.organization_governance_recall_app import (
    to_named_actor_dto,
    to_review_dto,
)
from app.orchestration.application.organization.organization_native_app import (
    to_organization_dto,
)
from app.orchestration.application.organization.organization_orchestrator_record_app import (
    to_orchestrator_decision_dto,
)
from app.orchestration.schema.organization.orchestration_owner_decision_inbox_schema import (
    OpenOwnerDecisionItemSchema,
    OpenOwnerDecisionsResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

_OPEN_OWNER_DECISIONS_PATH = "/internal/v1/organizations/owner-decisions/open"


def _to_open_owner_decision_item_dto(
    *,
    item: OpenOwnerDecisionItemSchema,
) -> OpenOwnerDecisionItemDto:
    """Convert one validated B6 decision item into its immutable DTO.

    Args:
        item: Strictly validated B6 open owner decision item.
    Return:
        Immutable open owner decision item DTO.
    """
    team_decision = item.team_decision
    review = item.review
    leader = item.leader
    orchestrator_decision = item.orchestrator_decision
    result = OpenOwnerDecisionItemDto(
        organization=to_organization_dto(organization=item.organization),
        team_id=item.team_id,
        team_name=item.team_name,
        team_decision=to_owner_decision_dto(decision=team_decision)
        if team_decision is not None
        else None,
        review=to_review_dto(review=review) if review is not None else None,
        leader=to_named_actor_dto(actor=leader) if leader is not None else None,
        orchestrator_decision=to_orchestrator_decision_dto(
            decision=orchestrator_decision,
            organization_id=item.organization.organization_id,
            decision_id=None,
        )
        if orchestrator_decision is not None
        else None,
    )
    return result


def _parse_open_owner_decisions(payload: JsonValue) -> OpenOwnerDecisionsResponseDict:
    """Validate and convert a raw B6 JSON response payload into typed wire dicts.

    Args:
        payload: Raw decoded JSON value from B6.
    Return:
        Validated B6 open owner decisions response dictionary.
    """
    schema = OpenOwnerDecisionsResponse.model_validate(payload)
    result = OpenOwnerDecisionsResponseDto(
        decisions=tuple(_to_open_owner_decision_item_dto(item=item) for item in schema.decisions),
    ).to_dict()
    return result


def _primary_projects_by_workspace(
    *,
    entries: tuple[ConsoleProjectInboxEntryDto, ...],
) -> dict[str, ConsoleProjectInboxEntryDto]:
    """Select the earliest-created Console project for each canonical workspace string.

    Args:
        entries: Loaded Console project inbox entries.
    Return:
        Mapping from canonical workspace UUID string to earliest-created project entry.
    """
    primary: dict[str, ConsoleProjectInboxEntryDto] = {}
    for entry in entries:
        current = primary.get(entry.workspace_id)
        if current is None or (entry.created_at_ms, entry.project_id) < (
            current.created_at_ms,
            current.project_id,
        ):
            primary[entry.workspace_id] = entry
    return primary


def _to_gateway_decision_item(
    *,
    item: OpenOwnerDecisionItemDict,
    primary_project: ConsoleProjectInboxEntryDto | None,
) -> GatewayOpenOwnerDecisionItemDict:
    """Attach the resolved Console project (or null when orphaned) to one B6 item.

    Args:
        item: Validated B6 decision item dictionary.
        primary_project: Earliest-created Console project for the workspace, or None if orphaned.
    Return:
        Complete Gateway open owner decision item dictionary.
    """
    result = GatewayOpenOwnerDecisionItemDict(
        projectId=primary_project.project_id if primary_project is not None else None,
        projectName=primary_project.display_name if primary_project is not None else None,
        organization=item["organization"],
        teamId=item["teamId"],
        teamName=item["teamName"],
        teamDecision=item["teamDecision"],
        review=item["review"],
        leader=item["leader"],
        orchestratorDecision=item["orchestratorDecision"],
    )
    return result


def _build_inbox_response(
    *,
    project_entries: tuple[ConsoleProjectInboxEntryDto, ...],
    decisions: list[OpenOwnerDecisionItemDict],
) -> OwnerDecisionInboxResponseDict:
    """Join B6 open decisions with Console projects, workspace counts, and schedule attention.

    Args:
        project_entries: Live Console project entries ordered by updated_at_ms DESC, project_id ASC.
        decisions: Validated B6 open owner decision items in upstream order.
    Return:
        Joined G6 owner decision inbox response dictionary.
    """
    primary_by_workspace = _primary_projects_by_workspace(entries=project_entries)
    open_counts_by_workspace: dict[str, int] = {}
    gateway_decisions: list[GatewayOpenOwnerDecisionItemDict] = []

    for item in decisions:
        raw_workspace_id = item["organization"]["workspaceId"]
        if raw_workspace_id is None:
            raise ValueError("open owner decision organization must carry workspaceId")
        ws_str = str(UUID(raw_workspace_id))
        open_counts_by_workspace[ws_str] = open_counts_by_workspace.get(ws_str, 0) + 1
        primary = primary_by_workspace.get(ws_str)
        gateway_decisions.append(_to_gateway_decision_item(item=item, primary_project=primary))

    by_project: list[ProjectOpenDecisionCountDict] = [
        ProjectOpenDecisionCountDto(
            project_id=entry.project_id,
            workspace_id=UUID(entry.workspace_id),
            open_decision_count=open_counts_by_workspace.get(entry.workspace_id, 0),
            schedule_attention_count=entry.schedule_attention_count,
        ).to_dict()
        for entry in project_entries
    ]
    result = OwnerDecisionInboxResponseDict(
        totalCount=len(gateway_decisions),
        byProject=by_project,
        decisions=gateway_decisions,
    )
    return result


class OrganizationOwnerDecisionInboxApplication:
    """Forward the global B6 open owner-decision catalog read to Orchestration."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            calling: Request-scoped caller carrying upstream authorization.
        Return:
            None.
        """
        self._calling = calling

    async def fetch_open_owner_decisions(
        self,
    ) -> OrchestrationOutcomeDto[OpenOwnerDecisionsResponseDict]:
        """Read all OPEN owner decisions across ACTIVE linked Organizations once.

        Args:
            None.
        Return:
            Original source HTTP status and typed B6 open decisions or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=_OPEN_OWNER_DECISIONS_PATH,
            parse_result=_parse_open_owner_decisions,
            result_statuses=(status.HTTP_200_OK,),
        )
        return result


async def read_owner_decision_inbox(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
) -> OrchestrationOutcomeDto[OwnerDecisionInboxResponseDict]:
    """Read the global G6 owner decision inbox joined with Console projects and schedule attention.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        Original B6 HTTP status with joined inbox response or backend error passthrough.
    """
    project_entries = await load_project_inbox_entries(database=database)
    outcome = await OrganizationOwnerDecisionInboxApplication(
        calling=orchestration_calling
    ).fetch_open_owner_decisions()
    read = outcome.response
    if "decisions" not in read:
        error_result = OrchestrationOutcomeDto[OwnerDecisionInboxResponseDict](
            status_code=outcome.status_code,
            body_kind=outcome.body_kind,
            response=read,
        )
        return error_result
    inbox = _build_inbox_response(
        project_entries=project_entries,
        decisions=read["decisions"],
    )
    result = OrchestrationOutcomeDto[OwnerDecisionInboxResponseDict](
        status_code=outcome.status_code,
        body_kind=outcome.body_kind,
        response=inbox,
    )
    return result
