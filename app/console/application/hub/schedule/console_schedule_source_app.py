"""Read-only source receipt verification for scheduled local executions."""

from __future__ import annotations

from uuid import UUID

import httpx
from fastapi import status
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_invalid_error,
)
from app.console.schema.hub.console_schedule_schema import (
    ScheduledAction,
    ScheduledChatAction,
    ScheduledDagAction,
    ScheduledDiscussionAction,
)
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    DagRunInspectionResponseDict,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    DagRunInspectionResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatErrorCodeEnum
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionStatusEnum
from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleReportStatusEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunDriverStatusEnum,
    DagRunEscalationReasonCodeEnum,
    DagRunMemberStateEnum,
    DagRunStateEnum,
    DagRunTerminalDispositionEnum,
    SettlementQualityEnum,
)

_DAG_RUN_INSPECTION_ADAPTER: TypeAdapter[DagRunInspectionResponseDict] = TypeAdapter(
    DagRunInspectionResponseDict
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
    """Revalidate one immutable action snapshot from storage.

    Args:
        action_json: Persisted JSON string representing a ScheduledAction.
    Return:
        Validated ScheduledAction union member.
    """
    result = TypeAdapter(ScheduledAction).validate_json(action_json)
    return result


def _allowed_chat_thread_ids(
    *,
    base_thread_id: str,
    occurrence_id: str,
    schedule: ScheduleORM | None,
) -> set[str]:
    """Return valid chat thread identifiers (unsuffixed or per-occurrence suffixed) for receipt check.

    Args:
        base_thread_id: Declared base thread_id in ScheduledChatAction.
        occurrence_id: Occurrence identifier being verified.
        schedule: Optional owning ScheduleORM row.
    Return:
        Set of valid thread identifiers tied to this schedule occurrence.
    """
    from app.console.application.hub.schedule.console_schedule_continuity_app import (
        resolve_scheduled_chat_thread_id,
    )

    suffixed = resolve_scheduled_chat_thread_id(
        base_thread_id=base_thread_id,
        occurrence_id=occurrence_id,
        team_id=schedule.team_id if schedule is not None else None,
        cron_expression=schedule.cron_expression if schedule is not None else "",
    )
    return {base_thread_id, suffixed}


async def _resolve_failure_report(
    *,
    session: AsyncSession,
    row: ScheduledOccurrenceORM,
    action: ScheduledAction,
    execution_id: str | None,
    error: str | None,
    orchestration_calling: OrchestrationCalling | None,
) -> tuple[str, str | None]:
    """Accept failure only with a matching terminal source receipt; keep ambiguity unknown.

    Args:
        session: Open async console database session.
        row: Target ScheduledOccurrenceORM row.
        action: Validated ScheduledAction snapshot for the occurrence.
        execution_id: Optional upstream or chat receipt execution identifier.
        error: Optional reported failure explanation.
        orchestration_calling: Optional Orchestration caller for upstream verification.
    Return:
        Tuple of resolved occurrence status value and normalized error detail.
    """
    if execution_id is None:
        return (
            ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
            "Failure outcome lacks a verified terminal source receipt",
        )
    if isinstance(action, ScheduledChatAction):
        from app.console.database.console_chat_orm import ChatTurnReceiptORM

        schedule = await session.get(ScheduleORM, row.schedule_id)
        allowed_threads = _allowed_chat_thread_ids(
            base_thread_id=action.request.thread_id,
            occurrence_id=row.occurrence_id,
            schedule=schedule,
        )
        receipt = await session.get(ChatTurnReceiptORM, execution_id)
        if (
            receipt is None
            or receipt.thread_id not in allowed_threads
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
        if isinstance(action, ScheduledDagAction):
            if workspace_id is None:
                return (
                    ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                    "DAG failure readback has no bound workspace",
                )
            inspection = await _read_dag_run_inspection(
                calling=orchestration_calling,
                workspace_id=workspace_id,
                execution_id=execution_id,
            )
            run = inspection.run
            if (
                str(run.dag_run_id) != execution_id
                or str(run.workspace_id) != workspace_id
                or run.created_at_ms < earliest_ms
            ):
                return (
                    ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                    "DAG failure readback does not match this occurrence",
                )
            if str(run.state) == DagRunStateEnum.ABORTED.value:
                return (ScheduleReportStatusEnum.FAILED.value, error or "DAG run aborted")
            if str(run.state) in {
                DagRunStateEnum.SETTLED.value,
                DagRunStateEnum.CANDIDATE_READY.value,
            }:
                raise console_conflict_error("DAG run settled despite a reported failure")
            return (
                ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
                "DAG source has no terminal failure state",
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
    """Read the owning source before accepting a run ID, running state, or completion.

    Args:
        session: Open async console database session.
        row: Target ScheduledOccurrenceORM row.
        action: Validated ScheduledAction snapshot for the occurrence.
        execution_id: Upstream or chat receipt execution identifier.
        requested_status: Target ScheduleReportStatusEnum value being verified.
        orchestration_calling: Optional Orchestration caller for upstream verification.
    Return:
        None.
    """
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
            if requested_status == ScheduleReportStatusEnum.PARKED.value:
                raise console_conflict_error("Parked status is only supported for DAG schedules")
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
        if isinstance(action, ScheduledDagAction):
            if workspace_id is None:
                raise console_conflict_error("DAG schedule has no bound workspace")
            inspection = await _read_dag_run_inspection(
                calling=orchestration_calling,
                workspace_id=workspace_id,
                execution_id=execution_id,
            )
            run = inspection.run
            if (
                str(run.dag_run_id) != execution_id
                or str(run.workspace_id) != workspace_id
                or run.created_at_ms < earliest_ms
            ):
                raise console_conflict_error(
                    "DAG-run source identity does not match this occurrence"
                )
            if requested_status == ScheduleReportStatusEnum.COMPLETED.value:
                delivered_completed = (
                    str(run.state) == DagRunStateEnum.ACTIVE.value
                    and inspection.driver_status == DagRunDriverStatusEnum.IDLE.value
                    and inspection.terminal_disposition
                    == DagRunTerminalDispositionEnum.DELIVERED.value
                )
                if (
                    str(run.state)
                    not in {
                        DagRunStateEnum.SETTLED.value,
                        DagRunStateEnum.CANDIDATE_READY.value,
                    }
                    and not delivered_completed
                ):
                    raise console_conflict_error("DAG-run source has not reached settled status")
            if requested_status == ScheduleReportStatusEnum.PARKED.value:
                idle_halted = (
                    str(run.state) == DagRunStateEnum.ACTIVE.value
                    and inspection.driver_status == DagRunDriverStatusEnum.IDLE.value
                    and str(inspection.terminal_disposition)
                    in {
                        DagRunTerminalDispositionEnum.HOLD_UNRESOLVED.value,
                        DagRunTerminalDispositionEnum.NEEDS_USER_DECISION.value,
                    }
                )
                indeterminate_source = (
                    inspection.settlement_quality == SettlementQualityEnum.INDETERMINATE
                    or (
                        inspection.active_escalation is not None
                        and str(inspection.active_escalation.reason_code)
                        == DagRunEscalationReasonCodeEnum.EFFECTOR_INDETERMINATE.value
                    )
                )
                if (
                    str(run.state) != DagRunStateEnum.HUMAN_REVIEW.value
                    and not idle_halted
                    and not indeterminate_source
                ):
                    raise console_conflict_error(
                        "DAG-run source is not halted awaiting human or owner review"
                    )
                return
            if requested_status == ScheduleReportStatusEnum.RUNNING.value:
                has_running_member = (
                    inspection.driver_status == DagRunDriverStatusEnum.RUNNING.value
                    or str(run.state)
                    in {
                        DagRunStateEnum.SETTLED.value,
                        DagRunStateEnum.CANDIDATE_READY.value,
                    }
                    or run.total_turns_used > 0
                    or any(
                        str(member.member_state) == DagRunMemberStateEnum.WORKING.value
                        or member.turns_used > 0
                        or (member.active_snapshot_id is not None and member.attempt_epoch > 0)
                        for member in inspection.members
                    )
                )
                if not has_running_member:
                    raise console_conflict_error(
                        "DAG run has no source member with an active execution snapshot"
                    )
            return
    except (BaseExcept, httpx.HTTPError, OSError) as error:
        raise console_conflict_error("Source execution readback could not be verified") from error
    raise console_invalid_error(message="Unsupported schedule action")


async def _read_dag_run_inspection(
    *,
    calling: OrchestrationCalling,
    workspace_id: str,
    execution_id: str,
) -> DagRunInspectionResponse:
    """Read one DAG run through Orchestration's canonical Rust parser.

    Args:
        calling: Authenticated Orchestration caller.
        workspace_id: Workspace UUID string owning the DAG run.
        execution_id: DAG run UUID string to inspect.
    Return:
        Validated DagRunInspectionResponse snapshot.
    """
    outcome: OrchestrationOutcomeDto[DagRunInspectionResponseDict] = await DagRunApplication(
        calling=calling
    ).inspect_dag_run(
        workspace_id=UUID(workspace_id),
        dag_run_id=UUID(execution_id),
    )
    if (
        outcome.status_code != status.HTTP_200_OK
        or outcome.body_kind is not UpstreamReplyKind.RESULT
    ):
        raise console_conflict_error("DAG-run source readback was rejected")
    try:
        result = _DAG_RUN_INSPECTION_ADAPTER.validate_python(outcome.response, strict=True)
        response = DagRunInspectionResponse.model_validate(result)
    except (ValidationError, ValueError) as error:
        raise console_conflict_error("DAG-run inspection could not be validated") from error
    return response


async def _verify_completed_receipt(
    *,
    session: AsyncSession,
    row: ScheduledOccurrenceORM,
    execution_id: str,
    orchestration_calling: OrchestrationCalling | None,
) -> None:
    """Require an exact persisted chat turn receipt before reporting completion.

    Args:
        session: Open async console database session.
        row: Target ScheduledOccurrenceORM row.
        execution_id: Persisted chat turn identifier to verify.
        orchestration_calling: Unused optional Orchestration caller for signature parity.
    Return:
        None.
    """
    from app.console.database.console_chat_orm import ChatTurnReceiptORM

    action = _action_from_json(action_json=row.action_json)
    if not isinstance(action, ScheduledChatAction):
        raise console_conflict_error("Chat receipt cannot complete a non-chat schedule")
    schedule = await session.get(ScheduleORM, row.schedule_id)
    allowed_threads = _allowed_chat_thread_ids(
        base_thread_id=action.request.thread_id,
        occurrence_id=row.occurrence_id,
        schedule=schedule,
    )
    receipt = await session.get(ChatTurnReceiptORM, execution_id)
    if (
        receipt is None
        or receipt.turn_id != execution_id
        or receipt.thread_id not in allowed_threads
        or receipt.workspace_id != row.workspace_id
        or receipt.execution_status != "completed"
        or receipt.created_at_ms < (row.dispatch_started_at_ms or row.due_at_ms)
    ):
        raise console_conflict_error("Chat completion does not match a durable source receipt")
