"""Application operations for the Orchestration DAG-run lane."""

from functools import partial
from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_item_cleanup_db import hard_delete_console_dag_run_rows
from app.orchestration.application.dag_run.dag_run_run_parsers import (
    parse_added_member,
    parse_create_dag_run,
    parse_dag_run_inspection,
    parse_dag_run_list,
    parse_delete_dag_run,
    parse_forge_create_dag_run,
    parse_killed_members,
    validate_create_dag_run_status,
    validate_create_scope,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_run_inner_dto import (
    AddDagRunMemberCommandDto,
    CreateDagRunCommandDto,
    ForgeCreateDagRunCommandDto,
    KillDagRunMemberCommandDto,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    CreateDagRunResponseDict,
    DagRunInspectionResponseDict,
    DagRunListResponseDict,
    DeleteDagRunResponseDict,
    ForgeCreateDagRunResponseDict,
    KillDagRunMemberResponseDict,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunMemberDict,
)
from app.orchestration.application.orchestration_command_utils import (
    ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
    execute_orchestration_operation,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    AddDagRunMemberRequest,
    CreateDagRunRequest,
    ForgeCreateDagRunRequest,
    KillDagRunMemberRequest,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.orchestration_filter import (
    MAX_DAG_RUN_LIST_SIZE,
    DagRunListFilter,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind


class DagRunApplication:
    """Forward Orchestration DAG-run operations without taking domain authority."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind one request-scoped Orchestration caller.

        Args:
            calling: Request-scoped authenticated Orchestration caller.
        Return:
            None.
        """
        self._calling = calling

    async def create_dag_run(
        self,
        workspace_id: UUID,
        request: CreateDagRunRequest,
    ) -> OrchestrationOutcomeDto[CreateDagRunResponseDict]:
        """Create or replay one DAG run through Orchestration.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            request: Strict public run command.
        Return:
            Source status and typed run creation result.
        """
        validate_create_scope(workspace_id=workspace_id, scope=request.scope)
        command: CreateDagRunCommandDto = request.to_inner_dto()
        path = f"/v1/workspaces/{workspace_id}/dag-runs"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(parse_create_dag_run, expected_workspace_id=workspace_id),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK, status.HTTP_201_CREATED),
            validate_result_status=validate_create_dag_run_status,
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
        )
        return result

    async def forge_create_dag_run(
        self,
        workspace_id: UUID,
        request: ForgeCreateDagRunRequest,
    ) -> OrchestrationOutcomeDto[ForgeCreateDagRunResponseDict]:
        """Create or replay a DAG run from a validated Forge baseline member.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            request: Strict Forge-backed run command.
        Return:
            Source status and typed run creation result.
        """
        validate_create_scope(workspace_id=workspace_id, scope=request.scope)
        command: ForgeCreateDagRunCommandDto = request.to_inner_dto()
        path = f"/v1/workspaces/{workspace_id}/dag-runs/forge-create"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(
                parse_forge_create_dag_run,
                expected_workspace_id=workspace_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK, status.HTTP_201_CREATED),
            validate_result_status=validate_create_dag_run_status,
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
        )
        return result

    async def fetch_dag_runs(
        self,
        workspace_id: UUID,
        filters: DagRunListFilter,
    ) -> OrchestrationOutcomeDto[DagRunListResponseDict]:
        """Read bounded DAG runs for one Workspace.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            filters: Optional bounded source query filter.
        Return:
            Source status and typed DAG-run list.
        """
        path = f"/v1/workspaces/{workspace_id}/dag-runs"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=path,
            parse_result=partial(
                parse_dag_run_list,
                expected_workspace_id=workspace_id,
                max_result_count=(
                    filters.limit if filters.limit is not None else MAX_DAG_RUN_LIST_SIZE
                ),
            ),
            params=filters.to_query_params(),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            body=None,
            validate_result_status=None,
        )
        return result

    async def inspect_dag_run(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
    ) -> OrchestrationOutcomeDto[DagRunInspectionResponseDict]:
        """Read one full DAG-run inspection snapshot.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            dag_run_id: DAG run selected by the Gateway path.
        Return:
            Source status and typed full inspection snapshot.
        """
        path = f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="GET",
            path=path,
            parse_result=partial(
                parse_dag_run_inspection,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
            ),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            body=None,
            params=None,
            validate_result_status=None,
        )
        return result

    async def add_dag_run_member(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: AddDagRunMemberRequest,
    ) -> OrchestrationOutcomeDto[DagRunMemberDict]:
        """Add one member to the selected DAG run.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            dag_run_id: DAG run selected by the Gateway path.
            request: Strict public member command.
        Return:
            Source status and typed member result.
        """
        command: AddDagRunMemberCommandDto = request.to_inner_dto()
        path = f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/members"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(
                parse_added_member,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
                expected_member_id=request.member_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_201_CREATED,),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
            validate_result_status=None,
        )
        return result

    async def kill_dag_run_member(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        member_id: UUID,
        request: KillDagRunMemberRequest,
    ) -> OrchestrationOutcomeDto[KillDagRunMemberResponseDict]:
        """Kill one member and return source-reported cascade members.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            dag_run_id: DAG run selected by the Gateway path.
            member_id: Member selected by the Gateway path.
            request: Required empty public request body.
        Return:
            Source status and typed killed member result.
        """
        command: KillDagRunMemberCommandDto = request.to_inner_dto()
        path = f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/members/{member_id}/kill"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(
                parse_killed_members,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
                expected_member_id=member_id,
            ),
            body=command.to_dict(),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            params=None,
            validate_result_status=None,
        )
        return result

    async def delete_dag_run(
        self,
        *,
        workspace_id: UUID,
        dag_run_id: UUID,
        session: AsyncSession,
    ) -> OrchestrationOutcomeDto[DeleteDagRunResponseDict]:
        """Authoritatively hard-delete one DAG run on Orchestration and clean Console rows.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            dag_run_id: DAG run selected by the Gateway path.
            session: Open async Console database session for local metadata cleanup.
        Return:
            Source status and typed DAG-run hard-delete receipt.
        """
        path = f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}"
        outcome = await execute_orchestration_operation(
            calling=self._calling,
            method="DELETE",
            path=path,
            parse_result=partial(
                parse_delete_dag_run,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
            ),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
            body=None,
            params=None,
            validate_result_status=None,
        )
        if outcome.body_kind is UpstreamReplyKind.RESULT:
            await hard_delete_console_dag_run_rows(session=session, dag_run_ids=(dag_run_id,))
            await session.commit()
        return outcome
