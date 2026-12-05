"""Application operations and parsers for the autonomous Swarm driver lane."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.swarm.swarm_driver_inner_dto import (
    LaunchAutonomousSwarmCommandDto,
    LaunchAutonomousSwarmInnerDto,
    PauseAutonomousSwarmCommandDto,
    ResumeAutonomousSwarmCommandDto,
    SwarmDriverControlInnerDto,
)
from app.orchestration.application.inner_dto.types.swarm.swarm_driver_types import (
    LaunchAutonomousSwarmResponseDict,
    SwarmDriverControlResponseDict,
)
from app.orchestration.application.orchestration_command_utils import (
    ORCHESTRATION_SWARM_EXCHANGE_POLICY,
    execute_orchestration_operation,
)
from app.orchestration.application.swarm.swarm_run_parsers import (
    parse_swarm_terminal_summary,
    validate_create_scope,
)
from app.orchestration.application.swarm.swarm_state_parsers import (
    parse_swarm_channel,
    parse_swarm_member,
    parse_swarm_run,
)
from app.orchestration.schema.swarm.orchestration_swarm_driver_control_schema import (
    PauseAutonomousSwarmRequest,
    ResumeAutonomousSwarmRequest,
)
from app.orchestration.schema.swarm.orchestration_swarm_driver_schema import (
    LaunchAutonomousSwarmRequest,
)
from app.orchestration.schema.swarm.orchestration_swarm_run_schema import (
    SwarmChannelScopeIdentity,
    SwarmMemberScopeIdentity,
    SwarmRunScopeIdentity,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.orchestration.swarm_enums import (
    SwarmDriverStatusEnum,
    SwarmTerminalDispositionEnum,
)
from app.shared.types.threaded_mapping import threaded_map
from app.shared.types.wire_scalar_types import parse_wire_enum
from app.shared.utils.wire_type_validation import (
    parse_wire_array,
    parse_wire_bool,
    require_wire_object,
    wire_optional,
)


def _validate_launch_swarm_status(
    status_code: int,
    result: LaunchAutonomousSwarmResponseDict,
) -> None:
    """Ensure launch HTTP status matches Orchestration's top-level replay indicator.

    Args:
        status_code: Original Orchestration HTTP status.
        result: Parsed autonomous launch response.
    Return:
        None.
    """
    expected_status = status.HTTP_200_OK if result["replayed"] else status.HTTP_201_CREATED
    if status_code != expected_status:
        raise ValueError("Autonomous Swarm launch replay marker does not match source HTTP status")


def _parse_launch_swarm_run(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
) -> LaunchAutonomousSwarmResponseDict:
    """Parse and scope-check an autonomous Swarm launch response.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
    Return:
        Typed autonomous Swarm launch response dictionary.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("run", "mainChannel", "members", "driverStatus", "replayed"),
        optional_keys=(),
    )
    run = parse_swarm_run(value=payload["run"])
    if run.workspace_id != expected_workspace_id or run.swarm_run_id.int == 0:
        raise ValueError("Launched Swarm run identity does not match its Workspace path")
    channel = parse_swarm_channel(value=payload["mainChannel"])
    expected_channel = SwarmChannelScopeIdentity(
        workspace_id=expected_workspace_id,
        swarm_run_id=run.swarm_run_id,
        channel_id=channel.channel_id,
    )
    observed_channel = SwarmChannelScopeIdentity(
        workspace_id=channel.workspace_id,
        swarm_run_id=channel.swarm_run_id,
        channel_id=channel.channel_id,
    )
    if expected_channel != observed_channel or channel.channel_id.int == 0:
        raise ValueError("Launched Swarm channel identity does not match its run")
    members = tuple(
        threaded_map(
            function=parse_swarm_member,
            values=parse_wire_array(value=payload["members"], label="members"),
        )
    )
    for member in members:
        expected_member = SwarmMemberScopeIdentity(
            workspace_id=expected_workspace_id,
            swarm_run_id=run.swarm_run_id,
            member_id=member.member_id,
        )
        observed_member = SwarmMemberScopeIdentity(
            workspace_id=member.workspace_id,
            swarm_run_id=member.swarm_run_id,
            member_id=member.member_id,
        )
        if expected_member != observed_member or member.member_id.int == 0:
            raise ValueError("Launched Swarm member identity does not match its run")
    driver_status = parse_wire_enum(
        enum_type=SwarmDriverStatusEnum,
        value=payload["driverStatus"],
    )
    replayed = parse_wire_bool(value=payload["replayed"], label="replayed")
    result = LaunchAutonomousSwarmInnerDto(
        run=run,
        main_channel=channel,
        members=members,
        driver_status=driver_status,
        replayed=replayed,
    ).to_dict()
    return result


def _parse_driver_control(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_swarm_run_id: UUID,
) -> SwarmDriverControlResponseDict:
    """Parse and scope-check an autonomous Swarm pause or resume response.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_swarm_run_id: Swarm run selected by the Gateway path.
    Return:
        Typed autonomous Swarm driver control response dictionary.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("run", "members", "driverStatus"),
        optional_keys=("terminalDisposition", "terminalSummary"),
    )
    run = parse_swarm_run(value=payload["run"])
    expected_run = SwarmRunScopeIdentity(
        workspace_id=expected_workspace_id,
        swarm_run_id=expected_swarm_run_id,
    )
    observed_run = SwarmRunScopeIdentity(
        workspace_id=run.workspace_id,
        swarm_run_id=run.swarm_run_id,
    )
    if expected_run != observed_run:
        raise ValueError("Swarm driver control run identity does not match its path")
    members = tuple(
        threaded_map(
            function=parse_swarm_member,
            values=parse_wire_array(value=payload["members"], label="members"),
        )
    )
    for member in members:
        expected_member = SwarmMemberScopeIdentity(
            workspace_id=expected_workspace_id,
            swarm_run_id=expected_swarm_run_id,
            member_id=member.member_id,
        )
        observed_member = SwarmMemberScopeIdentity(
            workspace_id=member.workspace_id,
            swarm_run_id=member.swarm_run_id,
            member_id=member.member_id,
        )
        if expected_member != observed_member or member.member_id.int == 0:
            raise ValueError("Swarm driver control member identity does not match its path")
    driver_status = parse_wire_enum(
        enum_type=SwarmDriverStatusEnum,
        value=payload["driverStatus"],
    )
    terminal_disposition = wire_optional(
        value=payload.get("terminalDisposition"),
        parser=partial(parse_wire_enum, SwarmTerminalDispositionEnum),
    )
    terminal_summary = wire_optional(
        value=payload.get("terminalSummary"),
        parser=parse_swarm_terminal_summary,
    )
    result = SwarmDriverControlInnerDto(
        run=run,
        members=members,
        driver_status=driver_status,
        terminal_disposition=terminal_disposition,
        terminal_summary=terminal_summary,
    ).to_dict()
    return result


class SwarmDriverApplication:
    """Forward autonomous Swarm launch, pause, and resume commands to Orchestration."""

    def __init__(self, calling: OrchestrationCalling) -> None:
        """Bind one request-scoped Orchestration caller.

        Args:
            calling: Request-scoped authenticated Orchestration caller.
        Return:
            None.
        """
        self._calling = calling

    async def launch_swarm_run(
        self,
        workspace_id: UUID,
        request: LaunchAutonomousSwarmRequest,
    ) -> OrchestrationOutcomeDto[LaunchAutonomousSwarmResponseDict]:
        """Launch or replay an autonomous Swarm run in Orchestration.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            request: Strict public autonomous launch request.
        Return:
            Source status and typed launch result or backend rejection.
        """
        validate_create_scope(workspace_id=workspace_id, scope=request.scope)
        command: LaunchAutonomousSwarmCommandDto = request.to_inner_dto()
        path = f"/v1/workspaces/{workspace_id}/swarms/launch"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(_parse_launch_swarm_run, expected_workspace_id=workspace_id),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK, status.HTTP_201_CREATED),
            validate_result_status=_validate_launch_swarm_status,
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_SWARM_EXCHANGE_POLICY,
        )
        return result

    async def pause_swarm_run(
        self,
        workspace_id: UUID,
        swarm_run_id: UUID,
        request: PauseAutonomousSwarmRequest,
    ) -> OrchestrationOutcomeDto[SwarmDriverControlResponseDict]:
        """Pause an active autonomous Swarm driver without aborting the run.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            swarm_run_id: Swarm run selected by the Gateway path.
            request: Strict public pause request.
        Return:
            Source status and typed control result or backend rejection.
        """
        command: PauseAutonomousSwarmCommandDto = request.to_inner_dto()
        path = f"/v1/workspaces/{workspace_id}/swarms/{swarm_run_id}/pause"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(
                _parse_driver_control,
                expected_workspace_id=workspace_id,
                expected_swarm_run_id=swarm_run_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_SWARM_EXCHANGE_POLICY,
        )
        return result

    async def resume_swarm_run(
        self,
        workspace_id: UUID,
        swarm_run_id: UUID,
        request: ResumeAutonomousSwarmRequest,
    ) -> OrchestrationOutcomeDto[SwarmDriverControlResponseDict]:
        """Resume a paused or idle active autonomous Swarm run.

        Args:
            workspace_id: Workspace selected by the Gateway path.
            swarm_run_id: Swarm run selected by the Gateway path.
            request: Strict public resume request.
        Return:
            Source status and typed control result or backend rejection.
        """
        command: ResumeAutonomousSwarmCommandDto = request.to_inner_dto()
        path = f"/v1/workspaces/{workspace_id}/swarms/{swarm_run_id}/resume"
        result = await execute_orchestration_operation(
            calling=self._calling,
            method="POST",
            path=path,
            parse_result=partial(
                _parse_driver_control,
                expected_workspace_id=workspace_id,
                expected_swarm_run_id=swarm_run_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK,),
            workspace_id=workspace_id,
            exchange_policy=ORCHESTRATION_SWARM_EXCHANGE_POLICY,
        )
        return result
