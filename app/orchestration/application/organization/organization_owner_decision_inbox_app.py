"""Source-preserving application for B6 open owner decisions and G6 global Inbox join."""

from collections import Counter
from collections.abc import Iterable
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.console.application.hub.console_project_organization_app import (
    ConsoleProjectInboxEntryDto,
    OpenScheduleCircuitDto,
    load_open_schedule_circuits,
    load_project_inbox_entries,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization.organization_owner_decision_inbox_inner_dto import (
    GatewayOpenScheduleCircuitItemDto,
    OpenDagRunEscalationItemDto,
    OpenDagRunEscalationsResponseDto,
    OpenOwnerDecisionItemDto,
    OpenOwnerDecisionsResponseDto,
    OrchestratorOpenOwnerDecisionItemDto,
    ProjectOpenDecisionCountDto,
    RecallReviewOpenOwnerDecisionItemDto,
    TeamOpenOwnerDecisionItemDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_owner_decision_inbox_types import (
    GatewayOpenDagRunEscalationItemDict,
    GatewayOpenOwnerDecisionItemDict,
    GatewayOpenScheduleCircuitItemDict,
    OpenDagRunEscalationItemDict,
    OpenDagRunEscalationsResponseDict,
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
    OpenDagRunEscalationItemSchema,
    OpenDagRunEscalationsResponse,
    OpenOwnerDecisionItemSchema,
    OpenOwnerDecisionsResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

_OPEN_OWNER_DECISIONS_PATH = "/internal/v1/organizations/owner-decisions/open"
_OPEN_DAG_RUN_ESCALATIONS_PATH = "/internal/v1/dag-runs/escalations/open"


def _to_open_owner_decision_item_dto(
    *,
    item: OpenOwnerDecisionItemSchema,
) -> OpenOwnerDecisionItemDto:
    """Convert one validated B6 decision item into its closed variant DTO.

    Args:
        item: Strictly validated B6 open owner decision item.
    Return:
        Closed OpenOwnerDecisionItemDto union member.
    """
    organization_dto = to_organization_dto(organization=item.organization)
    if item.orchestrator_decision is not None:
        orchestrator_result = OrchestratorOpenOwnerDecisionItemDto(
            organization=organization_dto,
            orchestrator_decision=to_orchestrator_decision_dto(
                decision=item.orchestrator_decision,
                organization_id=item.organization.organization_id,
                decision_id=None,
            ),
        )
        return orchestrator_result
    if item.team_decision is None or item.team_id is None or item.team_name is None:
        raise ValueError("Validated Team decision item is missing required team fields")
    team_decision_dto = to_owner_decision_dto(decision=item.team_decision)
    if item.review is not None and item.leader is not None:
        recall_result = RecallReviewOpenOwnerDecisionItemDto(
            organization=organization_dto,
            team_id=item.team_id,
            team_name=item.team_name,
            team_decision=team_decision_dto,
            review=to_review_dto(review=item.review),
            leader=to_named_actor_dto(actor=item.leader),
        )
        return recall_result
    team_result = TeamOpenOwnerDecisionItemDto(
        organization=organization_dto,
        team_id=item.team_id,
        team_name=item.team_name,
        team_decision=team_decision_dto,
    )
    return team_result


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


def _to_open_dag_run_escalation_item_dto(
    *,
    item: OpenDagRunEscalationItemSchema,
) -> OpenDagRunEscalationItemDto:
    """Convert one validated open DAG-run escalation item into its immutable DTO.

    Args:
        item: Strictly validated open DAG-run escalation item.
    Return:
        Immutable open DAG-run escalation item DTO.
    """
    result = OpenDagRunEscalationItemDto(
        workspace_id=item.workspace_id,
        dag_run_id=item.dag_run_id,
        escalation_id=item.escalation_id,
        reason_code=item.reason_code,
        lifecycle_status=item.lifecycle_status,
        summary=item.summary,
        failed_member_ids=tuple(item.failed_member_ids),
        opened_at_ms=item.opened_at_ms,
        resolved_at_ms=item.resolved_at_ms,
        resolved_by=item.resolved_by,
    )
    return result


def _parse_open_dag_run_escalations(payload: JsonValue) -> OpenDagRunEscalationsResponseDict:
    """Validate and convert a raw open DAG-run escalations JSON payload into wire dicts.

    Args:
        payload: Raw decoded JSON value from /internal/v1/dag-runs/escalations/open.
    Return:
        Validated open DAG-run escalations response dictionary.
    """
    schema = OpenDagRunEscalationsResponse.model_validate(payload)
    result = OpenDagRunEscalationsResponseDto(
        escalations=tuple(
            _to_open_dag_run_escalation_item_dto(item=item) for item in schema.escalations
        ),
    ).to_dict()
    return result


def _primary_projects(
    *,
    keyed_entries: Iterable[tuple[str, ConsoleProjectInboxEntryDto]],
) -> dict[str, ConsoleProjectInboxEntryDto]:
    """Select the earliest-created Console project of each key.

    Args:
        keyed_entries: Lookup key and project pairs.
    Return:
        Mapping from key to its earliest-created project entry.
    """
    primary: dict[str, ConsoleProjectInboxEntryDto] = {}
    for key, entry in sorted(
        keyed_entries, key=lambda pair: (pair[1].created_at_ms, pair[1].project_id)
    ):
        primary.setdefault(key, entry)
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


def _to_gateway_escalation_item(
    *,
    item: OpenDagRunEscalationItemDict,
    primary_project: ConsoleProjectInboxEntryDto | None,
) -> GatewayOpenDagRunEscalationItemDict:
    """Attach the resolved Console project (or null when orphaned) to one escalation item.

    Args:
        item: Validated open DAG-run escalation dictionary.
        primary_project: Earliest-created Console project for the workspace, or None if orphaned.
    Return:
        Complete Gateway open DAG-run escalation item dictionary.
    """
    result = GatewayOpenDagRunEscalationItemDict(
        projectId=primary_project.project_id if primary_project is not None else None,
        projectName=primary_project.display_name if primary_project is not None else None,
        workspaceId=item["workspaceId"],
        dagRunId=item["dagRunId"],
        escalationId=item["escalationId"],
        reasonCode=item["reasonCode"],
        lifecycleStatus=item["lifecycleStatus"],
        summary=item["summary"],
        failedMemberIds=item["failedMemberIds"],
        openedAtMs=item["openedAtMs"],
        resolvedAtMs=item["resolvedAtMs"],
        resolvedBy=item["resolvedBy"],
    )
    return result


def _to_gateway_circuit_item(
    *,
    circuit: OpenScheduleCircuitDto,
    primary_project: ConsoleProjectInboxEntryDto | None,
) -> GatewayOpenScheduleCircuitItemDict:
    """Attach the resolved Console project (or null when unmapped) to one open schedule circuit.

    Args:
        circuit: Open schedule circuit DTO loaded from ConsoleDatabase.
        primary_project: Earliest-created matching Console project, or None if unmapped.
    Return:
        Complete Gateway open schedule circuit item dictionary.
    """
    result = GatewayOpenScheduleCircuitItemDto(
        project_id=primary_project.project_id if primary_project is not None else None,
        project_name=primary_project.display_name if primary_project is not None else None,
        schedule_id=circuit.schedule_id,
        title=circuit.title,
        workspace_id=circuit.workspace_id,
        circuit_open_at_ms=circuit.circuit_open_at_ms,
        consecutive_failures=circuit.consecutive_failures,
        consecutive_degraded_count=circuit.consecutive_degraded_count,
        max_consecutive_failures=circuit.max_consecutive_failures,
        deadman_alerted_at_ms=circuit.deadman_alerted_at_ms,
        last_run_status=circuit.last_run_status,
        blocking_occurrence_id=circuit.blocking_occurrence_id,
        blocking_occurrence_status=circuit.blocking_occurrence_status,
        blocking_execution_id=circuit.blocking_execution_id,
    ).to_dict()
    return result


def _resolve_circuit_project(
    *,
    workspace_id: str | None,
    primary_by_key: dict[str, ConsoleProjectInboxEntryDto],
) -> ConsoleProjectInboxEntryDto | None:
    """Resolve the matching Console project for a ScheduleORM.workspace_id value.

    Args:
        workspace_id: ScheduleORM.workspace_id value (workspace UUID or project id).
        primary_by_key: Lookup table keyed by canonical workspace_id and project_id.
    Return:
        Matching earliest-created project entry, or None if unmapped.
    """
    if workspace_id is None:
        return None
    direct = primary_by_key.get(workspace_id)
    if direct is not None:
        return direct
    try:
        canonical = str(UUID(workspace_id))
    except ValueError:
        return None
    return primary_by_key.get(canonical)


def _build_inbox_response(
    *,
    project_entries: tuple[ConsoleProjectInboxEntryDto, ...],
    decisions: list[OpenOwnerDecisionItemDict],
    escalations: list[OpenDagRunEscalationItemDict],
    schedule_circuits: tuple[OpenScheduleCircuitDto, ...],
) -> OwnerDecisionInboxResponseDict:
    """Join B6 decisions, open DAG-run escalations, and schedule circuits with Console projects.

    Args:
        project_entries: Live Console project entries ordered by updated_at_ms DESC, project_id ASC.
        decisions: Validated B6 open owner decision items in upstream order.
        escalations: Validated open DAG-run escalation items in upstream order.
        schedule_circuits: Open schedule circuit breaker entries from ConsoleDatabase.
    Return:
        Joined G6 owner decision inbox response dictionary.
    """
    primary_by_workspace = _primary_projects(
        keyed_entries=((entry.workspace_id, entry) for entry in project_entries)
    )
    primary_by_key = _primary_projects(
        keyed_entries=(
            (key, entry)
            for entry in project_entries
            for key in (entry.workspace_id, entry.project_id)
        )
    )
    open_counts_by_workspace: Counter[str] = Counter()
    gateway_decisions: list[GatewayOpenOwnerDecisionItemDict] = []

    for item in decisions:
        raw_workspace_id = item["organization"]["workspaceId"]
        if raw_workspace_id is None:
            raise ValueError("open owner decision organization must carry workspaceId")
        ws_str = str(UUID(raw_workspace_id))
        open_counts_by_workspace[ws_str] += 1
        primary = primary_by_workspace.get(ws_str)
        gateway_decisions.append(_to_gateway_decision_item(item=item, primary_project=primary))

    gateway_escalations = [
        _to_gateway_escalation_item(
            item=esc,
            primary_project=primary_by_workspace.get(str(UUID(esc["workspaceId"]))),
        )
        for esc in escalations
    ]
    gateway_circuits = [
        _to_gateway_circuit_item(
            circuit=circuit,
            primary_project=_resolve_circuit_project(
                workspace_id=circuit.workspace_id,
                primary_by_key=primary_by_key,
            ),
        )
        for circuit in schedule_circuits
    ]

    by_project: list[ProjectOpenDecisionCountDict] = [
        ProjectOpenDecisionCountDto(
            project_id=entry.project_id,
            workspace_id=UUID(entry.workspace_id),
            open_decision_count=open_counts_by_workspace[entry.workspace_id],
            schedule_attention_count=entry.schedule_attention_count,
        ).to_dict()
        for entry in project_entries
    ]
    result = OwnerDecisionInboxResponseDict(
        totalCount=len(gateway_decisions),
        byProject=by_project,
        decisions=gateway_decisions,
        dagRunEscalations=gateway_escalations,
        scheduleCircuits=gateway_circuits,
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
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_open_dag_run_escalations(
        self,
    ) -> OrchestrationOutcomeDto[OpenDagRunEscalationsResponseDict]:
        """Read all OPEN HUMAN_REVIEW DAG-run escalations across all workspaces once.

        Args:
            None.
        Return:
            Original source HTTP status and typed open escalations or backend error.
        """
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=_OPEN_DAG_RUN_ESCALATIONS_PATH,
            parse_result=_parse_open_dag_run_escalations,
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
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
    inbox_app = OrganizationOwnerDecisionInboxApplication(calling=orchestration_calling)
    outcome = await inbox_app.fetch_open_owner_decisions()
    read = outcome.response
    if "decisions" not in read:
        error_result = OrchestrationOutcomeDto[OwnerDecisionInboxResponseDict](
            status_code=outcome.status_code,
            body_kind=outcome.body_kind,
            response=read,
        )
        return error_result
    escalations_outcome = await inbox_app.fetch_open_dag_run_escalations()
    escalations_read = escalations_outcome.response
    if "escalations" not in escalations_read:
        escalations_error = OrchestrationOutcomeDto[OwnerDecisionInboxResponseDict](
            status_code=escalations_outcome.status_code,
            body_kind=escalations_outcome.body_kind,
            response=escalations_read,
        )
        return escalations_error
    schedule_circuits = await load_open_schedule_circuits(database=database)
    inbox = _build_inbox_response(
        project_entries=project_entries,
        decisions=read["decisions"],
        escalations=escalations_read["escalations"],
        schedule_circuits=schedule_circuits,
    )
    result = OrchestrationOutcomeDto[OwnerDecisionInboxResponseDict](
        status_code=outcome.status_code,
        body_kind=outcome.body_kind,
        response=inbox,
    )
    return result
