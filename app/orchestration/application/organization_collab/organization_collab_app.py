"""Application operations and wire parsers for 2-tier Organization Collaborations."""

from dataclasses import replace
from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.mcp_registry.console_mcp_dag_launch_app import (
    resolve_launch_mcp_servers_from_database,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_item_cleanup_db import hard_delete_console_dag_run_rows
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.organization_collab.organization_collab_inner_dto import (
    DeleteOrganizationCollabResponseDto,
    OrganizationCollabDelegatedReceiptDto,
    OrganizationCollabInspectionResponseDto,
    OrganizationCollabLaunchCommandDto,
    OrganizationCollabListResponseDto,
    OrganizationCollabPacketDto,
    OrganizationCollabSessionDto,
    OrganizationCollabTeamRunDto,
)
from app.orchestration.application.inner_dto.types.organization_collab.organization_collab_types import (
    DeleteOrganizationCollabResponseDict,
    OrganizationCollabInspectionResponseDict,
    OrganizationCollabListResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.schema.organization_collab.orchestration_organization_collab_request_schema import (
    OrganizationCollabLaunchRequest,
)
from app.orchestration.schema.organization_collab.orchestration_organization_collab_schema import (
    DeleteOrganizationCollabResponse,
    OrganizationCollabDelegatedReceiptSchema,
    OrganizationCollabInspectionResponse,
    OrganizationCollabListResponse,
    OrganizationCollabPacketSchema,
    OrganizationCollabSessionSchema,
    OrganizationCollabTeamRunSchema,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.filter_module.orchestration_filter import (
    MAX_ORG_COLLAB_LIST_SIZE,
    OrganizationCollabListFilter,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.organization_collab_enums import (
    OrganizationCollabDelegationTriggerEnum,
    OrganizationCollabPacketKindEnum,
    OrganizationCollabSelectionModeEnum,
    OrganizationCollabStateEnum,
    OrganizationCollabTeamRunStateEnum,
    OrganizationCollabUnitKindEnum,
)


def _to_session_dto(*, session: OrganizationCollabSessionSchema) -> OrganizationCollabSessionDto:
    """Convert one validated collaboration session schema into its immutable DTO.

    Args:
        session: Strictly validated collaboration session schema.
    Return:
        Immutable OrganizationCollabSessionDto.
    """
    result = OrganizationCollabSessionDto(
        collab_session_id=session.collab_session_id,
        organization_id=session.organization_id,
        workspace_id=session.workspace_id,
        request_id=session.request_id,
        title=session.title,
        prompt=session.prompt,
        state=OrganizationCollabStateEnum(session.state),
        selection_mode=OrganizationCollabSelectionModeEnum(session.selection_mode),
        selected_team_ids=tuple(session.selected_team_ids),
        ceo_full_delegation=session.ceo_full_delegation,
        max_peer_rejection_rounds=session.max_peer_rejection_rounds,
        peer_rejection_count=session.peer_rejection_count,
        human_review_reason=session.human_review_reason,
        owner_inbox_item_id=session.owner_inbox_item_id,
        created_at_ms=session.created_at_ms,
        updated_at_ms=session.updated_at_ms,
    )
    return result


def _to_team_run_dto(*, team_run: OrganizationCollabTeamRunSchema) -> OrganizationCollabTeamRunDto:
    """Convert one validated collaboration team run schema into its immutable DTO.

    Args:
        team_run: Strictly validated child team run schema.
    Return:
        Immutable OrganizationCollabTeamRunDto.
    """
    result = OrganizationCollabTeamRunDto(
        team_run_ordinal=team_run.team_run_ordinal,
        team_id=team_run.team_id,
        team_name=team_run.team_name,
        dag_run_id=team_run.dag_run_id,
        attempt_round=team_run.attempt_round,
        run_state=OrganizationCollabTeamRunStateEnum(team_run.run_state),
        worktree_ref=team_run.worktree_ref,
        promoted_commit_oid=team_run.promoted_commit_oid,
        started_at_ms=team_run.started_at_ms,
        settled_at_ms=team_run.settled_at_ms,
    )
    return result


def _to_packet_dto(
    *,
    packet: OrganizationCollabPacketSchema,
    expected_collab_session_id: UUID,
) -> OrganizationCollabPacketDto:
    """Validate session scope and convert one collaboration packet into its immutable DTO.

    Args:
        packet: Strictly validated collaboration packet schema.
        expected_collab_session_id: Collaboration session UUID owning this inspection.
    Return:
        Immutable OrganizationCollabPacketDto.
    """
    if packet.collab_session_id != expected_collab_session_id:
        raise ValueError("Collaboration packet belongs to a different collabSessionId")
    result = OrganizationCollabPacketDto(
        packet_id=packet.packet_id,
        collab_session_id=packet.collab_session_id,
        seq=packet.seq,
        packet_kind=OrganizationCollabPacketKindEnum(packet.packet_kind),
        source_dag_run_id=packet.source_dag_run_id,
        from_unit_kind=OrganizationCollabUnitKindEnum(packet.from_unit_kind),
        from_team_id=packet.from_team_id,
        from_display_name=packet.from_display_name,
        to_unit_kind=OrganizationCollabUnitKindEnum(packet.to_unit_kind),
        to_team_id=packet.to_team_id,
        to_display_name=packet.to_display_name,
        summary=packet.summary,
        body_markdown=packet.body_markdown,
        decision_request=packet.decision_request,
        risk_and_status=packet.risk_and_status,
        acceptance_criteria=tuple(packet.acceptance_criteria),
        worktree_snapshot_oid=packet.worktree_snapshot_oid,
        created_at_ms=packet.created_at_ms,
    )
    return result


def _to_delegated_receipt_dto(
    *,
    receipt: OrganizationCollabDelegatedReceiptSchema,
    expected_collab_session_id: UUID,
) -> OrganizationCollabDelegatedReceiptDto:
    """Validate session scope and convert one delegated decision receipt into its immutable DTO.

    Args:
        receipt: Strictly validated delegated receipt schema.
        expected_collab_session_id: Collaboration session UUID owning this inspection.
    Return:
        Immutable OrganizationCollabDelegatedReceiptDto.
    """
    if receipt.collab_session_id != expected_collab_session_id:
        raise ValueError("Delegated decision receipt belongs to a different collabSessionId")
    result = OrganizationCollabDelegatedReceiptDto(
        receipt_id=receipt.receipt_id,
        collab_session_id=receipt.collab_session_id,
        seq=receipt.seq,
        trigger_reason=OrganizationCollabDelegationTriggerEnum(receipt.trigger_reason),
        decision_summary=receipt.decision_summary,
        rationale_markdown=receipt.rationale_markdown,
        within_workspace_sandbox=receipt.within_workspace_sandbox,
        recorded_at_ms=receipt.recorded_at_ms,
    )
    return result


def _validate_list_session_scope(
    *,
    session: OrganizationCollabSessionSchema,
    expected_organization_id: UUID,
) -> None:
    """Fence a listed collaboration session to its requested Organization path.

    Args:
        session: Validated collaboration session schema.
        expected_organization_id: Organization UUID selected by the route path.
    """
    if session.organization_id != expected_organization_id:
        raise ValueError("Collaboration session escaped its Organization path")


def _validate_inspect_session_scope(
    *,
    session: OrganizationCollabSessionSchema,
    expected_organization_id: UUID,
    expected_collab_session_id: UUID,
) -> None:
    """Fence an inspected collaboration session to its Organization and session UUIDs.

    Args:
        session: Validated collaboration session schema.
        expected_organization_id: Organization UUID selected by the route path.
        expected_collab_session_id: Session UUID selected by the inspect path.
    """
    _validate_list_session_scope(
        session=session,
        expected_organization_id=expected_organization_id,
    )
    if session.collab_session_id != expected_collab_session_id:
        raise ValueError("Collaboration inspection answered a different collabSessionId")


def _validate_launch_session_scope(
    *,
    session: OrganizationCollabSessionSchema,
    expected_organization_id: UUID,
    expected_workspace_id: UUID,
    expected_request_id: UUID,
) -> None:
    """Fence a launched collaboration session to its Organization, workspace, and request IDs.

    Args:
        session: Validated collaboration session schema.
        expected_organization_id: Organization UUID selected by the route path.
        expected_workspace_id: Workspace UUID from the launch command.
        expected_request_id: Request UUID from the launch command.
    """
    _validate_list_session_scope(
        session=session,
        expected_organization_id=expected_organization_id,
    )
    if session.workspace_id != expected_workspace_id:
        raise ValueError("Collaboration launch answered a different workspaceId")
    if session.request_id != expected_request_id:
        raise ValueError("Collaboration launch answered a different requestId")


def _parse_collab_list(
    payload: JsonValue,
    *,
    expected_organization_id: UUID,
    max_result_count: int,
) -> OrganizationCollabListResponseDict:
    """Parse and Organization-fence a collaboration session list response.

    Args:
        payload: Decoded Orchestration JSON payload.
        expected_organization_id: Organization UUID selected by the route path.
        max_result_count: Maximum number of sessions requested.
    Return:
        Validated camelCase collaboration list response dictionary.
    """
    schema = OrganizationCollabListResponse.model_validate(payload)
    if len(schema.sessions) > max_result_count:
        raise ValueError("Collaboration list exceeded the requested result limit")
    for session in schema.sessions:
        _validate_list_session_scope(
            session=session,
            expected_organization_id=expected_organization_id,
        )
    result = OrganizationCollabListResponseDto(
        sessions=tuple(_to_session_dto(session=session) for session in schema.sessions),
    ).to_dict()
    return result


def _to_inspection_dict(
    *,
    schema: OrganizationCollabInspectionResponse,
) -> OrganizationCollabInspectionResponseDict:
    """Serialize a validated collaboration inspection response into camelCase wire form.

    Args:
        schema: Scope-checked OrganizationCollabInspectionResponse.
    Return:
        Validated camelCase collaboration inspection response dictionary.
    """
    session_id = schema.session.collab_session_id
    result = OrganizationCollabInspectionResponseDto(
        session=_to_session_dto(session=schema.session),
        team_runs=tuple(_to_team_run_dto(team_run=item) for item in schema.team_runs),
        packets=tuple(
            _to_packet_dto(packet=packet, expected_collab_session_id=session_id)
            for packet in schema.packets
        ),
        delegated_receipts=tuple(
            _to_delegated_receipt_dto(receipt=receipt, expected_collab_session_id=session_id)
            for receipt in schema.delegated_receipts
        ),
    ).to_dict()
    return result


def _parse_collab_launch(
    payload: JsonValue,
    *,
    expected_organization_id: UUID,
    expected_workspace_id: UUID,
    expected_request_id: UUID,
) -> OrganizationCollabInspectionResponseDict:
    """Parse and launch-fence a collaboration launch response.

    Args:
        payload: Decoded Orchestration JSON payload.
        expected_organization_id: Organization UUID selected by the route path.
        expected_workspace_id: Workspace UUID from launch command.
        expected_request_id: Request UUID from launch command.
    Return:
        Validated camelCase collaboration inspection response dictionary.
    """
    schema = OrganizationCollabInspectionResponse.model_validate(payload)
    _validate_launch_session_scope(
        session=schema.session,
        expected_organization_id=expected_organization_id,
        expected_workspace_id=expected_workspace_id,
        expected_request_id=expected_request_id,
    )
    result = _to_inspection_dict(schema=schema)
    return result


def _parse_collab_inspection(
    payload: JsonValue,
    *,
    expected_organization_id: UUID,
    expected_collab_session_id: UUID,
) -> OrganizationCollabInspectionResponseDict:
    """Parse and inspect-fence a collaboration inspection response.

    Args:
        payload: Decoded Orchestration JSON payload.
        expected_organization_id: Organization UUID selected by the route path.
        expected_collab_session_id: Session UUID selected by inspect path.
    Return:
        Validated camelCase collaboration inspection response dictionary.
    """
    schema = OrganizationCollabInspectionResponse.model_validate(payload)
    _validate_inspect_session_scope(
        session=schema.session,
        expected_organization_id=expected_organization_id,
        expected_collab_session_id=expected_collab_session_id,
    )
    result = _to_inspection_dict(schema=schema)
    return result


def _parse_collab_delete(
    payload: JsonValue,
    *,
    expected_organization_id: UUID,
    expected_collab_session_id: UUID,
) -> DeleteOrganizationCollabResponseDict:
    """Parse and fence a collaboration hard-delete response.

    Args:
        payload: Decoded Orchestration JSON payload.
        expected_organization_id: Organization UUID selected by the route path.
        expected_collab_session_id: Session UUID selected by the delete path.
    Return:
        Validated camelCase collaboration hard-delete receipt dictionary.
    """
    schema = DeleteOrganizationCollabResponse.model_validate(payload)
    if schema.organization_id != expected_organization_id:
        raise ValueError("Collaboration delete answered a different organizationId")
    if schema.collab_session_id != expected_collab_session_id:
        raise ValueError("Collaboration delete answered a different collabSessionId")
    result = DeleteOrganizationCollabResponseDto(
        organization_id=schema.organization_id,
        collab_session_id=schema.collab_session_id,
        deleted=schema.deleted,
        deleted_dag_run_ids=tuple(schema.deleted_dag_run_ids),
    ).to_dict()
    return result


async def _resolve_effective_collab_launch_command(
    *,
    request: OrganizationCollabLaunchRequest,
    database: ConsoleDatabase,
    runner_calling: RunnerCalling,
) -> OrganizationCollabLaunchCommandDto:
    """Resolve workspace-scoped R2 MCP servers when omitted on collaboration launch.

    Args:
        request: Strictly validated public collaboration launch request.
        database: ConsoleDatabase used to load R2 MCP catalog rows.
        runner_calling: Pooled Runner caller for mandatory CLI config sync.
    Return:
        OrganizationCollabLaunchCommandDto carrying injected or explicit MCP servers.
    """
    command: OrganizationCollabLaunchCommandDto = request.to_inner_dto()
    if request.mcp_servers is not None:
        return command
    resolved_servers = await resolve_launch_mcp_servers_from_database(
        database=database,
        workspace_id=request.workspace_id,
        runner_calling=runner_calling,
    )
    if not resolved_servers:
        return command
    result = replace(
        command,
        mcp_servers=tuple(server.to_inner_dto() for server in resolved_servers),
    )
    return result


class OrganizationCollabApplication:
    """Forward 2-tier Organization collaboration launch and inspection to Orchestration."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind one request-scoped Orchestration caller.

        Args:
            calling: Request-scoped authenticated Orchestration caller.
        Return:
            None.
        """
        self._calling = calling

    async def launch_collaboration(
        self,
        *,
        organization_id: UUID,
        request: OrganizationCollabLaunchRequest,
        database: ConsoleDatabase,
        runner_calling: RunnerCalling,
    ) -> OrchestrationOutcomeDto[OrganizationCollabInspectionResponseDict]:
        """Launch or replay a 2-tier Organization collaboration session in Orchestration.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            request: Strict public collaboration launch request.
            database: ConsoleDatabase for R2 MCP catalog resolution when omitted.
            runner_calling: Runner caller for mandatory MCP config reconciliation.
        Return:
            Original source HTTP status and typed inspection result or backend rejection.
        """
        command = await _resolve_effective_collab_launch_command(
            request=request,
            database=database,
            runner_calling=runner_calling,
        )
        path = f"/v1/organizations/{organization_id}/collaborations/launch"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(
                _parse_collab_launch,
                expected_organization_id=organization_id,
                expected_workspace_id=request.workspace_id,
                expected_request_id=request.request_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK, status.HTTP_201_CREATED),
            workspace_id=request.workspace_id,
            params=None,
            validate_result_status=None,
        )
        return result

    async def list_collaborations(
        self,
        *,
        organization_id: UUID,
        filters: OrganizationCollabListFilter,
    ) -> OrchestrationOutcomeDto[OrganizationCollabListResponseDict]:
        """List bounded 2-tier collaboration sessions for one Organization.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            filters: Optional bounded source query filter.
        Return:
            Original source HTTP status and typed session list or backend rejection.
        """
        path = f"/v1/organizations/{organization_id}/collaborations"
        max_count = filters.limit if filters.limit is not None else MAX_ORG_COLLAB_LIST_SIZE
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=path,
            parse_result=partial(
                _parse_collab_list,
                expected_organization_id=organization_id,
                max_result_count=max_count,
            ),
            params=filters.to_query_params(),
            body=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def inspect_collaboration(
        self,
        *,
        organization_id: UUID,
        collab_session_id: UUID,
    ) -> OrchestrationOutcomeDto[OrganizationCollabInspectionResponseDict]:
        """Inspect one 2-tier collaboration session with child runs, packets, and receipts.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            collab_session_id: Canonical collaboration session UUID from the public route.
        Return:
            Original source HTTP status and typed inspection result or backend rejection.
        """
        path = f"/v1/organizations/{organization_id}/collaborations/{collab_session_id}"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=path,
            parse_result=partial(
                _parse_collab_inspection,
                expected_organization_id=organization_id,
                expected_collab_session_id=collab_session_id,
            ),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def delete_collaboration(
        self,
        *,
        organization_id: UUID,
        collab_session_id: UUID,
        session: AsyncSession,
    ) -> OrchestrationOutcomeDto[DeleteOrganizationCollabResponseDict]:
        """Authoritatively hard-delete one collaboration session and clean Console metadata.

        Args:
            organization_id: Canonical Organization UUID from the public route.
            collab_session_id: Canonical collaboration session UUID from the public route.
            session: Open async Console database session for child DAG-run cleanup.
        Return:
            Original source HTTP status and typed delete receipt or backend rejection.
        """
        path = f"/v1/organizations/{organization_id}/collaborations/{collab_session_id}"
        outcome = await execute_orchestration_operation(
            calling=self._calling,
            method="DELETE",
            path=path,
            parse_result=partial(
                _parse_collab_delete,
                expected_organization_id=organization_id,
                expected_collab_session_id=collab_session_id,
            ),
            result_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        if outcome.body_kind is UpstreamReplyKind.RESULT and "deletedDagRunIds" in outcome.response:
            deleted_run_ids = outcome.response["deletedDagRunIds"]
            if deleted_run_ids:
                await hard_delete_console_dag_run_rows(
                    session=session,
                    dag_run_ids=deleted_run_ids,
                )
                await session.commit()
        return outcome
