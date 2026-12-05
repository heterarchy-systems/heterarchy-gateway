"""Read-only source receipt verification for scheduled local executions."""

from __future__ import annotations

from uuid import UUID

import httpx
from fastapi import status
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.database.console_hub_orm import ScheduledOccurrenceORM
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_invalid_error,
)
from app.console.schema.hub.console_schedule_schema import (
    ScheduledAction,
    ScheduledChatAction,
    ScheduledDiscussionAction,
    ScheduledSwarmAction,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.swarm.swarm_run_types import (
    SwarmRunInspectionResponseDict,
)
from app.orchestration.application.swarm.swarm_run_app import SwarmRunApplication
from app.orchestration.schema.swarm.orchestration_swarm_run_schema import (
    SwarmRunInspectionResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatErrorCodeEnum
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionStatusEnum
from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleReportStatusEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.swarm_enums import (
    SwarmDriverStatusEnum,
    SwarmMemberStateEnum,
    SwarmRunModeEnum,
    SwarmRunStateEnum,
    SwarmTerminalDispositionEnum,
)

_SWARM_INSPECTION_ADAPTER: TypeAdapter[SwarmRunInspectionResponseDict] = TypeAdapter(
    SwarmRunInspectionResponseDict
)
_UNCERTAIN_CHAT_ERRORS = {
    ConsoleChatErrorCodeEnum.CLI_TIMEOUT.value,
    ConsoleChatErrorCodeEnum.CLI_ROUTE_UNAVAILABLE.value,
}
_TERMINAL_CHAT_FAILURES = {
    ConsoleChatErrorCodeEnum.CLI_FAILED.value,
    ConsoleChatErrorCodeEnum.CLI_AUTH_REQUIRED.value,
    ConsoleChatErrorCodeEnum.CLI_NOT_FOUND.value,
    ConsoleChatErrorCodeEnum.CLI_BUSY.value,
}


def _action_from_json(*, action_json: str) -> ScheduledAction:
    """Revalidate one immutable action snapshot from storage."""
    result = TypeAdapter(ScheduledAction).validate_json(action_json)
    return result


async def _resolve_failure_report(
    *,
    session: AsyncSession,
    row: ScheduledOccurrenceORM,
    action: ScheduledAction,
    execution_id: str | None,
    error: str | None,
    orchestration_calling: OrchestrationCalling | None,
) -> tuple[str, str | None]:
    """Accept failure only with a matching terminal source receipt; keep ambiguity unknown."""
    if execution_id is None:
        return (
            ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
            "Failure outcome lacks a verified terminal source receipt",
        )
    if isinstance(action, ScheduledChatAction):
        from app.console.database.console_chat_orm import ChatTurnReceiptORM

        receipt = await session.get(ChatTurnReceiptORM, execution_id)
        if (
            receipt is None
            or receipt.thread_id != action.request.thread_id
            or receipt.workspace_id != row.workspace_id
            or receipt.created_at_ms < (row.dispatch_started_at_ms or row.due_at_ms)
            or receipt.execution_status != "failed"
        ):
            return (
                ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                "Chat failure receipt could not be matched to this occurrence",
            )
        if receipt.error_code in _UNCERTAIN_CHAT_ERRORS:
            return (
                ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                "The Runner outcome is uncertain; this occurrence will not be resent",
            )
        if receipt.error_code in _TERMINAL_CHAT_FAILURES:
            return (ScheduleReportStatusEnum.FAILED.value, error or receipt.error_code)
        return (
            ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
            "Chat failure receipt is not a proven terminal outcome",
        )
    if orchestration_calling is None:
        return (
            ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
            "Orchestration failure readback is unavailable",
        )
    workspace_id = row.workspace_id
    earliest_ms = row.dispatch_started_at_ms or row.due_at_ms
    await session.rollback()
    try:
        if isinstance(action, ScheduledDiscussionAction):
            source = await ConsoleDiscussionApplication(
                orchestration_calling=orchestration_calling
            ).read_session(session_id=execution_id)
            if (
                source.session_id != execution_id
                or source.workspace_id != workspace_id
                or source.created_at_ms < earliest_ms
            ):
                return (
                    ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                    "Discussion failure readback does not match this occurrence",
                )
            if str(source.status) in {
                DiscussionStatusEnum.PARTIAL.value,
                DiscussionStatusEnum.UNAVAILABLE.value,
            }:
                return (ScheduleReportStatusEnum.FAILED.value, error or str(source.status))
            if str(source.status) == DiscussionStatusEnum.COMPLETED.value:
                raise console_conflict_error("Discussion completed despite a reported failure")
            return (
                ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                "Discussion source has no terminal failure state",
            )
        if isinstance(action, ScheduledSwarmAction):
            if workspace_id is None:
                return (
                    ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                    "Swarm failure readback has no bound workspace",
                )
            inspection = await _read_swarm_inspection(
                calling=orchestration_calling,
                workspace_id=workspace_id,
                execution_id=execution_id,
            )
            run = inspection.run
            if (
                str(run.swarm_run_id) != execution_id
                or str(run.workspace_id) != workspace_id
                or run.created_at_ms < earliest_ms
            ):
                return (
                    ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                    "Swarm failure readback does not match this occurrence",
                )
            if str(run.state) == SwarmRunStateEnum.ABORTED.value:
                return (ScheduleReportStatusEnum.FAILED.value, error or "Swarm aborted")
            if str(run.state) in {
                SwarmRunStateEnum.SETTLED.value,
                SwarmRunStateEnum.CANDIDATE_READY.value,
            }:
                raise console_conflict_error("Swarm settled despite a reported failure")
            return (
                ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                "Swarm source has no terminal failure state",
            )
    except BaseExcept, httpx.HTTPError, OSError:
        return (
            ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
            "Orchestration failure readback is uncertain",
        )
    return (
        ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
        "Unsupported scheduled action failure",
    )


async def _verify_source_execution(
    *,
    session: AsyncSession,
    row: ScheduledOccurrenceORM,
    action: ScheduledAction,
    execution_id: str | None,
    requested_status: str,
    orchestration_calling: OrchestrationCalling | None,
) -> None:
    """Read the owning source before accepting a run ID, running state, or completion."""
    if execution_id is None:
        raise console_invalid_error(message="Source execution ID is required")
    earliest_ms = row.dispatch_started_at_ms or row.due_at_ms
    if isinstance(action, ScheduledChatAction):
        if requested_status != ScheduleReportStatusEnum.COMPLETED.value:
            raise console_conflict_error(
                "Chat status is reported after its persisted turn completes"
            )
        await _verify_completed_receipt(
            session=session,
            row=row,
            execution_id=execution_id,
            orchestration_calling=orchestration_calling,
        )
        return
    if orchestration_calling is None:
        raise console_conflict_error("Orchestration readback is unavailable")
    workspace_id = row.workspace_id
    await session.rollback()
    try:
        if isinstance(action, ScheduledDiscussionAction):
            source = await ConsoleDiscussionApplication(
                orchestration_calling=orchestration_calling
            ).read_session(session_id=execution_id)
            if (
                source.session_id != execution_id
                or source.workspace_id != workspace_id
                or source.created_at_ms < earliest_ms
            ):
                raise console_conflict_error(
                    "Discussion source identity does not match this occurrence"
                )
            if requested_status == ScheduleReportStatusEnum.RUNNING.value and (
                str(source.status) != DiscussionStatusEnum.RUNNING.value
            ):
                raise console_conflict_error("Discussion source has not reported a running state")
            if requested_status == ScheduleReportStatusEnum.COMPLETED.value and (
                str(source.status) != DiscussionStatusEnum.COMPLETED.value
            ):
                raise console_conflict_error("Discussion source has not reached completed status")
            if requested_status == ScheduleReportStatusEnum.RUN_CREATED.value and (
                str(source.status) == DiscussionStatusEnum.UNAVAILABLE.value
            ):
                raise console_conflict_error("Discussion source is not available")
            return
        if isinstance(action, ScheduledSwarmAction):
            if workspace_id is None:
                raise console_conflict_error("Swarm schedule has no bound workspace")
            inspection = await _read_swarm_inspection(
                calling=orchestration_calling,
                workspace_id=workspace_id,
                execution_id=execution_id,
            )
            run = inspection.run
            if (
                str(run.swarm_run_id) != execution_id
                or str(run.workspace_id) != workspace_id
                or run.created_at_ms < earliest_ms
            ):
                raise console_conflict_error("Swarm source identity does not match this occurrence")
            if requested_status == ScheduleReportStatusEnum.COMPLETED.value:
                hybrid_completed = (
                    str(action.request.mode.kind) != SwarmRunModeEnum.STANDALONE.value
                    and str(run.state) == SwarmRunStateEnum.ACTIVE.value
                    and inspection.driver_status == SwarmDriverStatusEnum.IDLE.value
                    and inspection.terminal_disposition
                    not in {
                        SwarmTerminalDispositionEnum.HOLD_UNRESOLVED.value,
                        SwarmTerminalDispositionEnum.NEEDS_USER_DECISION.value,
                    }
                )
                if (
                    str(run.state)
                    not in {
                        SwarmRunStateEnum.SETTLED.value,
                        SwarmRunStateEnum.CANDIDATE_READY.value,
                    }
                    and not hybrid_completed
                ):
                    raise console_conflict_error("Swarm source has not reached settled status")
            if requested_status == ScheduleReportStatusEnum.RUNNING.value:
                has_running_member = (
                    inspection.driver_status == SwarmDriverStatusEnum.RUNNING.value
                    or str(run.state)
                    in {
                        SwarmRunStateEnum.SETTLED.value,
                        SwarmRunStateEnum.CANDIDATE_READY.value,
                    }
                    or run.total_turns_used > 0
                    or any(
                        str(member.member_state) == SwarmMemberStateEnum.WORKING.value
                        or member.turns_used > 0
                        or (member.active_snapshot_id is not None and member.attempt_epoch > 0)
                        for member in inspection.members
                    )
                )
                if not has_running_member:
                    raise console_conflict_error(
                        "Swarm has no source member with an active execution snapshot"
                    )
            return
    except (BaseExcept, httpx.HTTPError, OSError) as error:
        raise console_conflict_error("Source execution readback could not be verified") from error
    raise console_invalid_error(message="Unsupported schedule action")


async def _read_swarm_inspection(
    *,
    calling: OrchestrationCalling,
    workspace_id: str,
    execution_id: str,
) -> SwarmRunInspectionResponse:
    """Read one Swarm through Orchestration's canonical Rust parser."""
    outcome: OrchestrationOutcomeDto[SwarmRunInspectionResponseDict] = await SwarmRunApplication(
        calling=calling
    ).inspect_swarm_run(
        workspace_id=UUID(workspace_id),
        swarm_run_id=UUID(execution_id),
    )
    if (
        outcome.status_code != status.HTTP_200_OK
        or outcome.body_kind is not UpstreamReplyKind.RESULT
    ):
        raise console_conflict_error("Swarm source readback was rejected")
    try:
        result = _SWARM_INSPECTION_ADAPTER.validate_python(outcome.response, strict=True)
        response = SwarmRunInspectionResponse.model_validate(result)
    except (ValidationError, ValueError) as error:
        raise console_conflict_error("Swarm inspection could not be validated") from error
    return response


async def _verify_completed_receipt(
    *,
    session: AsyncSession,
    row: ScheduledOccurrenceORM,
    execution_id: str,
    orchestration_calling: OrchestrationCalling | None,
) -> None:
    """Require an exact persisted chat turn receipt before reporting completion."""
    from app.console.database.console_chat_orm import ChatTurnReceiptORM

    action = _action_from_json(action_json=row.action_json)
    if not isinstance(action, ScheduledChatAction):
        raise console_conflict_error("Chat receipt cannot complete a non-chat schedule")
    receipt = await session.get(ChatTurnReceiptORM, execution_id)
    if (
        receipt is None
        or receipt.turn_id != execution_id
        or receipt.thread_id != action.request.thread_id
        or receipt.workspace_id != row.workspace_id
        or receipt.execution_status != "completed"
        or receipt.created_at_ms < (row.dispatch_started_at_ms or row.due_at_ms)
    ):
        raise console_conflict_error("Chat completion does not match a durable source receipt")
