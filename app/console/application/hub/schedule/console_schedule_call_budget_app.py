"""Ask Orchestration whether a schedule may start another tick."""

from fastapi import status
from pydantic import TypeAdapter
from sqlalchemy import and_, or_, select

from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ScheduleBlockedPreflightError,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM, ScheduleORM
from app.console.schema.hub.console_schedule_call_budget_schema import ScheduleCallBudgetResponse
from app.console.schema.hub.console_schedule_schema import (
    ScheduledOccurrenceItem,
    ScheduleTrigger,
)
from app.console.utils.discussion_upstream_utils import forward_orchestration_json
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleExecutionKindEnum,
    ScheduleOccurrenceStatusEnum,
)
from app.shared.types.base_types import JsonValue

_CALL_BUDGET_PATH = "/internal/v1/schedule-call-budget"


async def _retry_once_schedule_later(
    *, database: ConsoleDatabase, occurrence: ScheduledOccurrenceItem
) -> None:
    """Give a blocked one-time schedule another run, because admission has used up its only one."""
    if not occurrence.trigger_key.startswith("due:"):
        return
    async with database.create_session() as session:
        schedule = await session.get(ScheduleORM, occurrence.schedule_id, with_for_update=True)
        if (
            schedule is None
            or not schedule.enabled
            or schedule.next_run_at_ms is not None
            or schedule.trigger_json is None
            or TypeAdapter(ScheduleTrigger).validate_json(schedule.trigger_json).kind != "once"
        ):
            return
        schedule.next_run_at_ms = now_epoch_ms() + int(
            ScheduleBudgetEnum.CALL_BUDGET_RETRY_DELAY_MS
        )
        schedule.admission_revision += 1
        await session.commit()


async def require_schedule_call_budget(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence: ScheduledOccurrenceItem,
) -> None:
    """Block the tick unless Orchestration allows the schedule more AI calls.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Authenticated Orchestration caller.
        occurrence: Claimed occurrence, which has made no call yet.
    Raises:
        ScheduleBlockedPreflightError: The budget is used up or could not be checked.
    """
    async with database.create_session() as session:
        rows = (
            await session.execute(
                select(
                    ScheduledOccurrenceORM.execution_kind,
                    ScheduledOccurrenceORM.execution_id,
                    ScheduledOccurrenceORM.dispatch_started_at_ms,
                )
                .where(
                    ScheduledOccurrenceORM.schedule_id == occurrence.schedule_id,
                    ScheduledOccurrenceORM.occurrence_id != occurrence.occurrence_id,
                    or_(
                        ScheduledOccurrenceORM.execution_id.is_not(None),
                        # The claim stamps the start time of blocked chats too.
                        and_(
                            ScheduledOccurrenceORM.execution_kind
                            == ScheduleExecutionKindEnum.CHAT.value,
                            ScheduledOccurrenceORM.dispatch_started_at_ms.is_not(None),
                            ScheduledOccurrenceORM.status
                            != ScheduleOccurrenceStatusEnum.BLOCKED.value,
                        ),
                    ),
                )
                .order_by(ScheduledOccurrenceORM.created_at_ms.desc())
                .limit(int(ScheduleBudgetEnum.CALL_BUDGET_OCCURRENCE_LIMIT))
            )
        ).all()
    discussion_ids: list[JsonValue] = []
    dag_run_ids: list[JsonValue] = []
    chat_times: list[JsonValue] = []
    for kind, execution_id, started_at_ms in rows:
        if kind == ScheduleExecutionKindEnum.CHAT.value:
            chat_times.append(started_at_ms)
        elif kind == ScheduleExecutionKindEnum.DAG.value:
            dag_run_ids.append(execution_id)
        else:
            discussion_ids.append(execution_id)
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
        await _retry_once_schedule_later(database=database, occurrence=occurrence)
        raise ScheduleBlockedPreflightError(
            f"AI call budget could not be checked: {error.message}"
        ) from error
    if not budget.allowed:
        await _retry_once_schedule_later(database=database, occurrence=occurrence)
        raise ScheduleBlockedPreflightError(
            f"blocked_call_budget: {budget.calls_used}/{budget.call_limit}"
            " AI calls in the last 24 hours"
        )
