"""Ask Orchestration whether a schedule may start another tick."""

from fastapi import status
from sqlalchemy import select

from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ScheduleBlockedPreflightError,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM
from app.console.schema.hub.console_schedule_call_budget_schema import ScheduleCallBudgetResponse
from app.console.utils.discussion_upstream_utils import forward_orchestration_json
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleExecutionKindEnum,
    ScheduleOccurrenceStatusEnum,
)
from app.shared.types.base_types import JsonValue

_CALL_BUDGET_PATH = "/internal/v1/schedule-call-budget"


async def require_schedule_call_budget(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    schedule_id: str,
    current_occurrence_id: str,
) -> None:
    """Block the tick unless Orchestration allows the schedule more AI calls.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Authenticated Orchestration caller.
        schedule_id: Schedule whose earlier occurrences are counted.
        current_occurrence_id: Claimed occurrence, which has made no call yet.
    Raises:
        ScheduleBlockedPreflightError: The budget is used up or could not be checked.
    """
    async with database.create_session() as session:
        rows = (
            await session.execute(
                select(
                    ScheduledOccurrenceORM.execution_kind,
                    ScheduledOccurrenceORM.execution_id,
                    ScheduledOccurrenceORM.status,
                    ScheduledOccurrenceORM.dispatch_started_at_ms,
                )
                .where(
                    ScheduledOccurrenceORM.schedule_id == schedule_id,
                    ScheduledOccurrenceORM.occurrence_id != current_occurrence_id,
                )
                .order_by(ScheduledOccurrenceORM.created_at_ms.desc())
                .limit(int(ScheduleBudgetEnum.CALL_BUDGET_OCCURRENCE_LIMIT))
            )
        ).all()
    discussion_ids: list[JsonValue] = []
    dag_run_ids: list[JsonValue] = []
    chat_times: list[JsonValue] = []
    for kind, execution_id, occurrence_status, started_at_ms in rows:
        if kind == ScheduleExecutionKindEnum.CHAT.value:
            # The claim stamps the start time of blocked chats too, though they never ran.
            if (
                started_at_ms is not None
                and occurrence_status != ScheduleOccurrenceStatusEnum.BLOCKED.value
            ):
                chat_times.append(started_at_ms)
        elif execution_id is not None:
            is_dag = kind == ScheduleExecutionKindEnum.DAG.value
            (dag_run_ids if is_dag else discussion_ids).append(execution_id)
    try:
        budget = await forward_orchestration_json(
            calling=orchestration_calling,
            method="POST",
            path=_CALL_BUDGET_PATH,
            model=ScheduleCallBudgetResponse,
            expected_statuses=(status.HTTP_200_OK,),
            body={
                "discussionSessionIds": discussion_ids,
                "dagRunIds": dag_run_ids,
                "chatStartedAtMs": chat_times,
            },
            params=None,
            normalizer=None,
        )
    except BaseExcept as error:
        # Nothing was launched yet, so a retry on the next tick is safe.
        raise ScheduleBlockedPreflightError(
            f"AI call budget could not be checked: {error.message}"
        ) from error
    if not budget.allowed:
        raise ScheduleBlockedPreflightError(
            f"blocked_call_budget: {budget.calls_used}/{budget.call_limit}"
            " AI calls in the last 24 hours"
        )
