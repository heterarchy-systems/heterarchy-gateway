"""Application operations and parsers for the autonomous DAG-run driver lane."""

from dataclasses import replace
from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.console.application.hub.schedule.console_schedule_approval_app import (
    clear_parked_schedule_occurrences_for_dag_run,
)
from app.console.application.mcp_registry.console_mcp_dag_launch_app import (
    resolve_launch_mcp_servers_from_database,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.dag_run.dag_run_run_parsers import (
    parse_dag_run_terminal_summary,
    validate_create_scope,
)
from app.orchestration.application.dag_run.dag_run_state_parsers import (
    parse_dag_run,
    parse_dag_run_member,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_driver_inner_dto import (
    DagRunDriverControlInnerDto,
    LaunchAutonomousDagRunCommandDto,
    LaunchAutonomousDagRunInnerDto,
    PauseAutonomousDagRunCommandDto,
    ResumeAutonomousDagRunCommandDto,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_driver_types import (
    DagRunDriverControlResponseDict,
    LaunchAutonomousDagRunResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
    execute_orchestration_operation,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_control_schema import (
    PauseAutonomousDagRunRequest,
    ResumeAutonomousDagRunRequest,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchAutonomousDagRunRequest,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    DagRunMemberScopeIdentity,
    DagRunScopeIdentity,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunTerminalDispositionEnum,
)
from app.shared.types.threaded_mapping import threaded_map
from app.shared.types.wire_scalar_types import parse_wire_enum
from app.shared.utils.wire_type_validation import (
    parse_wire_array,
    parse_wire_bool,
    require_wire_object,
    wire_optional,
)


def _validate_launch_dag_run_status(
    status_code: int,
    result: LaunchAutonomousDagRunResponseDict,
) -> None:
    """Ensure launch HTTP status matches Orchestration's top-level replay indicator.

    Args:
        status_code: Original Orchestration HTTP status.
        result: Parsed autonomous launch response.
    Return:
        None.
    """
    allowed = (
        (status.HTTP_200_OK,)
        if result["replayed"]
        else (status.HTTP_201_CREATED, status.HTTP_202_ACCEPTED)
    )
    if status_code not in allowed:
        raise ValueError(
            "Autonomous DAG-run launch replay marker does not match source HTTP status"
        )


def _parse_launch_dag_run(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
) -> LaunchAutonomousDagRunResponseDict:
    """Parse and scope-check an autonomous DAG-run launch response.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
    Return:
        Typed autonomous DAG-run launch response dictionary.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("run", "members", "driverStatus", "replayed"),
        optional_keys=(),
    )
    run = parse_dag_run(value=payload["run"])
    if run.workspace_id != expected_workspace_id or run.dag_run_id.int == 0:
        raise ValueError("Launched DAG-run identity does not match its Workspace path")
    members = tuple(
        threaded_map(
            function=parse_dag_run_member,
            values=parse_wire_array(value=payload["members"], label="members"),
        )
    )
    for member in members:
        expected_member = DagRunMemberScopeIdentity(
            workspace_id=expected_workspace_id,
            dag_run_id=run.dag_run_id,
            member_id=member.member_id,
        )
        observed_member = DagRunMemberScopeIdentity(
            workspace_id=member.workspace_id,
            dag_run_id=member.dag_run_id,
            member_id=member.member_id,
        )
        if expected_member != observed_member or member.member_id.int == 0:
            raise ValueError("Launched DAG-run member identity does not match its run")
    driver_status = parse_wire_enum(
        enum_type=DagRunDriverStatusEnum,
        value=payload["driverStatus"],
    )
    replayed = parse_wire_bool(value=payload["replayed"], label="replayed")
    result = LaunchAutonomousDagRunInnerDto(
        run=run,
        members=members,
        driver_status=driver_status,
        replayed=replayed,
    ).to_dict()
    return result


def _parse_driver_control(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
) -> DagRunDriverControlResponseDict:
    """Parse and scope-check an autonomous DAG-run pause or resume response.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_dag_run_id: DAG run selected by the Gateway path.
    Return:
        Typed autonomous DAG-run driver control response dictionary.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("run", "members", "driverStatus"),
        optional_keys=("terminalDisposition", "terminalSummary"),
    )
    run = parse_dag_run(value=payload["run"])
    expected_run = DagRunScopeIdentity(
        workspace_id=expected_workspace_id,
        dag_run_id=expected_dag_run_id,
    )
    observed_run = DagRunScopeIdentity(
        workspace_id=run.workspace_id,
        dag_run_id=run.dag_run_id,
    )
    if expected_run != observed_run:
        raise ValueError("DAG-run driver control run identity does not match its path")
    members = tuple(
        threaded_map(
            function=parse_dag_run_member,
            values=parse_wire_array(value=payload["members"], label="members"),
        )
    )
    for member in members:
        expected_member = DagRunMemberScopeIdentity(
            workspace_id=expected_workspace_id,
            dag_run_id=expected_dag_run_id,
            member_id=member.member_id,
        )
        observed_member = DagRunMemberScopeIdentity(
            workspace_id=member.workspace_id,
            dag_run_id=member.dag_run_id,
            member_id=member.member_id,
        )
        if expected_member != observed_member or member.member_id.int == 0:
            raise ValueError("DAG-run driver control member identity does not match its path")
    driver_status = parse_wire_enum(
        enum_type=DagRunDriverStatusEnum,
        value=payload["driverStatus"],
    )
    terminal_disposition = wire_optional(
        value=payload.get("terminalDisposition"),
        parser=partial(parse_wire_enum, DagRunTerminalDispositionEnum),
    )
    terminal_summary = wire_optional(
        value=payload.get("terminalSummary"),
        parser=parse_dag_run_terminal_summary,
    )
    result = DagRunDriverControlInnerDto(
        run=run,
        members=members,
        driver_status=driver_status,
        terminal_disposition=terminal_disposition,
        terminal_summary=terminal_summary,
    ).to_dict()
    return result


async def _resolve_effective_launch_command(
    *,
    workspace_id: UUID,
    request: LaunchAutonomousDagRunRequest,
    database: ConsoleDatabase,
    runner_calling: RunnerCalling,
) -> LaunchAutonomousDagRunCommandDto:
    """Resolve workspace-scoped R2 MCP servers when omitted on autonomous launch.

    Args:
        workspace_id: Target workspace UUID.
        request: Validated public autonomous launch request.
        database: ConsoleDatabase used to load R2 MCP catalog rows.
        runner_calling: Pooled Runner caller for mandatory CLI config sync.
    Return:
        LaunchAutonomousDagRunCommandDto carrying injected or explicit MCP servers.
    """
    command: LaunchAutonomousDagRunCommandDto = request.to_inner_dto()
    if request.mcp_servers is not None:
        return command
    resolved_servers = await resolve_launch_mcp_servers_from_database(
        database=database,
        workspace_id=workspace_id,
        runner_calling=runner_calling,
    )
    if not resolved_servers:
        return command
    result = replace(
        command,
        mcp_servers=tuple(server.to_inner_dto() for server in resolved_servers),
    )
    return result


class DagRunDriverApplication:
    """Forward autonomous DAG-run launch, pause, and resume commands to Orchestration."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind one request-scoped Orchestration caller.

        Args:
            calling: Request-scoped authenticated Orchestration caller.
        Return:
            None.
        """
        self._calling = calling

    async def launch_dag_run(
        self,
        workspace_id: UUID,
        request: LaunchAutonomousDagRunRequest,
        *,
        database: ConsoleDatabase,
        runner_calling: RunnerCalling,
    ) -> OrchestrationOutcomeDto[LaunchAutonomousDagRunResponseDict]:
        """Launch or replay an autonomous DAG run in Orchestration with R2 MCP resolution.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            request: Strict public autonomous launch request.
            database: ConsoleDatabase for R2 MCP catalog lookup when mcpServers is omitted.
            runner_calling: Runner caller for mandatory MCP config reconciliation.
        Return:
            Source status and typed launch result or backend rejection.
        """
        validate_create_scope(workspace_id=workspace_id, scope=request.scope)
        command = await _resolve_effective_launch_command(
            workspace_id=workspace_id,
            request=request,
            database=database,
            runner_calling=runner_calling,
        )
        result = await self._submit_launch_command(workspace_id=workspace_id, command=command)
        return result

    async def submit_prepared_dag_run(
        self,
        workspace_id: UUID,
        request: LaunchAutonomousDagRunRequest,
    ) -> OrchestrationOutcomeDto[LaunchAutonomousDagRunResponseDict]:
        """Forward a launch request whose MCP catalog and Runner config were already resolved.

        Args:
            workspace_id: Workspace selected by the Console/Schedule caller.
            request: Strict launch request already carrying pre-resolved MCP servers.
        Return:
            Source status and typed launch result or backend rejection.
        """
        validate_create_scope(workspace_id=workspace_id, scope=request.scope)
        command: LaunchAutonomousDagRunCommandDto = request.to_inner_dto()
        result = await self._submit_launch_command(workspace_id=workspace_id, command=command)
        return result

    async def _submit_launch_command(
        self,
        *,
        workspace_id: UUID,
        command: LaunchAutonomousDagRunCommandDto,
    ) -> OrchestrationOutcomeDto[LaunchAutonomousDagRunResponseDict]:
        """Execute POST /v1/workspaces/{workspace_id}/dag-runs/launch on Orchestration.

        Args:
            workspace_id: Target workspace UUID.
            command: Prepared launch command DTO.
        Return:
            Source status and typed launch result or backend rejection.
        """
        path = f"/v1/workspaces/{workspace_id}/dag-runs/launch"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(_parse_launch_dag_run, expected_workspace_id=workspace_id),
            body=command.to_dict(),
            result_statuses=(
                status.HTTP_200_OK,
                status.HTTP_201_CREATED,
                status.HTTP_202_ACCEPTED,
            ),
            validate_result_status=_validate_launch_dag_run_status,
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
        )
        return result

    async def pause_dag_run(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: PauseAutonomousDagRunRequest,
    ) -> OrchestrationOutcomeDto[DagRunDriverControlResponseDict]:
        """Pause an active autonomous DAG-run driver without aborting the run.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            dag_run_id: DAG run selected by the Gateway path.
            request: Strict public pause request.
        Return:
            Source status and typed control result or backend rejection.
        """
        command: PauseAutonomousDagRunCommandDto = request.to_inner_dto()
        path = f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/pause"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(
                _parse_driver_control,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
        )
        return result

    async def resume_dag_run(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        request: ResumeAutonomousDagRunRequest,
        *,
        database: ConsoleDatabase,
    ) -> OrchestrationOutcomeDto[DagRunDriverControlResponseDict]:
        """Resume a paused or idle active autonomous DAG run.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            dag_run_id: DAG run selected by the Gateway path.
            request: Strict public resume request.
            database: ConsoleDatabase for clearing linked parked schedule occurrences.
        Return:
            Source status and typed control result or backend rejection.
        """
        command: ResumeAutonomousDagRunCommandDto = request.to_inner_dto()
        path = f"/v1/workspaces/{workspace_id}/dag-runs/{dag_run_id}/resume"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(
                _parse_driver_control,
                expected_workspace_id=workspace_id,
                expected_dag_run_id=dag_run_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK, status.HTTP_202_ACCEPTED),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
        )
        if result.body_kind is UpstreamReplyKind.RESULT:
            await clear_parked_schedule_occurrences_for_dag_run(
                database=database,
                dag_run_id=dag_run_id,
                aborted=False,
            )
        return result
