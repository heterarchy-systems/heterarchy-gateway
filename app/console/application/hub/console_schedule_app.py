"""Console Hub schedule persistence and metadata coordination."""

from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import resolve_project_lock_keys
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_scheduled_run_app import create_manual_occurrence
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _prompt_text,
    _trigger_values,
    _validate_action_workspace,
    create_schedule_config,
)
from app.console.application.hub.schedule.console_schedule_projection_app import (
    load_schedules_for_response,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ConsoleItemMetaORM, ScheduleConfigORM, ScheduleORM
from app.console.exceptions.console_exceptions import console_conflict_error, console_invalid_error
from app.console.schema.hub.console_hub_schema import (
    ConsoleItemMeta,
    ConsoleItemMetaListResponse,
    UpsertConsoleItemMetaRequest,
)
from app.console.schema.hub.console_schedule_schema import (
    CreateScheduleRequest,
    RunScheduleNowRequest,
    ScheduledJobItem,
    SchedulesResponse,
    ToggleScheduleRequest,
)
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ConsoleExecutionModeEnum,
    ConsoleHubBudgetEnum,
    ConsoleItemKindEnum,
)


async def load_schedules(*, session: AsyncSession) -> list[ScheduledJobItem]:
    """Load schedules and their latest durable occurrence projections."""
    result = await load_schedules_for_response(session=session)
    return result


async def create_schedule_entry(
    *,
    session: AsyncSession,
    payload: CreateScheduleRequest,
) -> SchedulesResponse:
    """Persist one explicit trigger/action schedule intent."""
    now_ms = now_epoch_ms()
    existing = await load_schedules(session=session)
    created_at_ms = next_monotonic_epoch_ms(
        base_ms=now_ms,
        existing_timestamps=[item.created_at_ms for item in existing],
    )
    _validate_action_workspace(action=payload.action, workspace_id=payload.workspace_id)
    _, cron_expression, _, _, frequency_label = _trigger_values(trigger=payload.trigger)
    schedule_id = f"sched-{uuid4().hex[: int(ConsoleHubBudgetEnum.SCHEDULE_ID_HEX_LENGTH)]}"
    session.add(
        ScheduleORM(
            schedule_id=schedule_id,
            title=payload.title.strip(),
            workspace_id=payload.workspace_id.strip() if payload.workspace_id else None,
            workspace_name=payload.workspace_name.strip(),
            prompt_text=_prompt_text(action=payload.action).strip(),
            cron_expression=cron_expression,
            frequency_label=frequency_label,
            skill_package_id=payload.skill_package_id,
            enabled=True,
            last_run_at_ms=None,
            last_run_status=None,
            created_at_ms=created_at_ms,
        )
    )
    await create_schedule_config(
        session=session,
        schedule_id=schedule_id,
        trigger=payload.trigger,
        action=payload.action,
        skill_package_id=payload.skill_package_id,
        now_ms=now_ms,
    )
    await session.commit()
    result = SchedulesResponse(schedules=await load_schedules(session=session))
    return result


async def toggle_schedule_entry(
    *,
    session: AsyncSession,
    schedule_id: str,
    payload: ToggleScheduleRequest,
) -> SchedulesResponse:
    """Toggle whether future schedule occurrences may be admitted."""
    config = await session.get(ScheduleConfigORM, schedule_id)
    if payload.enabled and config is None:
        raise console_conflict_error("Legacy schedule intent is inactive and must be recreated")
    if config is not None:
        await session.execute(
            update(ScheduleConfigORM)
            .where(ScheduleConfigORM.schedule_id == schedule_id)
            .values(admission_revision=ScheduleConfigORM.admission_revision + 1)
            .execution_options(synchronize_session=False)
        )
    row = await session.get(ScheduleORM, schedule_id)
    if row is not None:
        row.enabled = payload.enabled
        await session.commit()
    result = SchedulesResponse(schedules=await load_schedules(session=session))
    return result


async def run_schedule_now_entry(
    *,
    session: AsyncSession,
    schedule_id: str,
    request_id: UUID,
) -> SchedulesResponse:
    """Admit a real local desktop occurrence using a stable manual request identity."""
    await create_manual_occurrence(
        session=session,
        schedule_id=schedule_id,
        request_id=request_id,
        now_ms=now_epoch_ms(),
    )
    result = SchedulesResponse(schedules=await load_schedules(session=session))
    return result


async def delete_schedule_entry(
    *,
    session: AsyncSession,
    schedule_id: str,
) -> SchedulesResponse:
    """Remove a schedule while preserving its independent occurrence history."""
    row = await session.get(ScheduleORM, schedule_id)
    config = await session.get(ScheduleConfigORM, schedule_id)
    if config is not None:
        await session.delete(config)
    if row is not None:
        await session.delete(row)
        await session.commit()
    result = SchedulesResponse(schedules=await load_schedules(session=session))
    return result


async def read_schedule_items(*, session: AsyncSession) -> list[ScheduledJobItem]:
    """Public reader for the read-only Console schedule projection."""
    result = await load_schedules(session=session)
    return result


def _resolve_optional_trimmed_str(
    *,
    incoming: str | None,
    existing_value: str | None,
) -> str | None:
    """Resolve an optional partial-patch string field, preserving when None and clearing on blank.

    Args:
        incoming: Optional field value from an upsert payload.
        existing_value: Current persisted column value when updating an existing row.
    Return:
        Trimmed string value, None when cleared, or existing_value when omitted.
    """
    if incoming is not None:
        cleaned = incoming.strip()
        result: str | None = cleaned if cleaned else None
        return result
    return existing_value


async def load_console_item_metadata(*, session: AsyncSession) -> list[ConsoleItemMeta]:
    """Read all persisted item rename, favorite, deletion, parent, and mode rows.

    Args:
        session: Open async console database session.
    Return:
        Ordered ConsoleItemMeta list.
    """
    stmt = select(ConsoleItemMetaORM).order_by(
        ConsoleItemMetaORM.updated_at_ms.desc(),
        ConsoleItemMetaORM.item_kind.asc(),
        ConsoleItemMetaORM.item_id.asc(),
    )
    rows = await session.scalars(stmt)
    result = [
        ConsoleItemMeta(
            item_kind=row.item_kind,
            item_id=row.item_id,
            workspace_id=row.workspace_id,
            custom_title=row.custom_title,
            is_favorite=row.is_favorite,
            is_deleted=row.is_deleted,
            parent_item_id=row.parent_item_id,
            execution_mode=row.execution_mode,
            updated_at_ms=row.updated_at_ms,
        )
        for row in rows
    ]
    return result


async def upsert_console_item_metadata(
    *,
    session: AsyncSession,
    payload: UpsertConsoleItemMetaRequest,
) -> list[ConsoleItemMeta]:
    """Upsert rename, favorite, deletion, parent, or execution mode metadata for one console item.

    Args:
        session: Open async console database session.
        payload: Validated upsert request.
    Return:
        Updated list of all ConsoleItemMeta rows.
    """
    now_ms = now_epoch_ms()
    existing = await session.get(
        ConsoleItemMetaORM,
        (payload.item_kind, payload.item_id),
    )
    ws_id = (
        payload.workspace_id
        if payload.workspace_id is not None
        else (existing.workspace_id if existing is not None else None)
    )
    custom_title = _resolve_optional_trimmed_str(
        incoming=payload.custom_title,
        existing_value=existing.custom_title if existing is not None else None,
    )
    parent_item_id = _resolve_optional_trimmed_str(
        incoming=payload.parent_item_id,
        existing_value=existing.parent_item_id if existing is not None else None,
    )
    execution_mode = _resolve_optional_trimmed_str(
        incoming=payload.execution_mode,
        existing_value=existing.execution_mode if existing is not None else None,
    )
    is_fav = (
        payload.is_favorite
        if payload.is_favorite is not None
        else (existing.is_favorite if existing is not None else False)
    )
    is_del = (
        payload.is_deleted
        if payload.is_deleted is not None
        else (existing.is_deleted if existing is not None else False)
    )
    if existing is None:
        session.add(
            ConsoleItemMetaORM(
                item_kind=payload.item_kind,
                item_id=payload.item_id,
                workspace_id=ws_id,
                custom_title=custom_title,
                is_favorite=is_fav,
                is_deleted=is_del,
                parent_item_id=parent_item_id,
                execution_mode=execution_mode,
                updated_at_ms=now_ms,
            )
        )
    else:
        existing.workspace_id = ws_id
        existing.custom_title = custom_title
        existing.is_favorite = is_fav
        existing.is_deleted = is_del
        existing.parent_item_id = parent_item_id
        existing.execution_mode = execution_mode
        existing.updated_at_ms = now_ms
    await session.commit()
    result = await load_console_item_metadata(session=session)
    return result


def _validate_item_metadata_payload(*, payload: UpsertConsoleItemMetaRequest) -> None:
    """Validate item_kind and execution_mode vocabularies before persisting metadata."""
    valid_kinds = {kind.value for kind in ConsoleItemKindEnum}
    if payload.item_kind not in valid_kinds:
        raise console_invalid_error(message="item_kind must be thread, dag, swarm, or workspace")
    if payload.execution_mode is not None:
        cleaned_mode = payload.execution_mode.strip()
        valid_modes = {mode.value for mode in ConsoleExecutionModeEnum}
        if cleaned_mode and cleaned_mode not in valid_modes:
            raise console_invalid_error(message="execution_mode must be dag, swarm, or chat")


async def upsert_item_metadata_checked(
    *,
    session: AsyncSession,
    payload: UpsertConsoleItemMetaRequest,
) -> ConsoleItemMetaListResponse:
    """Validate item_kind and execution_mode, persist metadata, and return response.

    Args:
        session: Open async console database session.
        payload: Item metadata upsert request.
    Return:
        ConsoleItemMetaListResponse with updated records.
    Raises:
        HTTPException: item_kind or execution_mode is outside allowed vocabularies.
    """
    _validate_item_metadata_payload(payload=payload)
    items = await upsert_console_item_metadata(session=session, payload=payload)
    result = ConsoleItemMetaListResponse(items=items)
    return result


async def upsert_item_metadata_locked(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    payload: UpsertConsoleItemMetaRequest,
) -> ConsoleItemMetaListResponse:
    """Validate and persist console item metadata, participating in project locks for workspaces.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped canonical identity lock registry.
        payload: Item metadata upsert request.
    Return:
        ConsoleItemMetaListResponse with updated records.
    """
    _validate_item_metadata_payload(payload=payload)
    await database.ensure_schema()
    if payload.item_kind != ConsoleItemKindEnum.WORKSPACE.value:
        session = database.create_session()
        try:
            items = await upsert_console_item_metadata(session=session, payload=payload)
        finally:
            await session.close()
        return ConsoleItemMetaListResponse(items=items)

    target_ids = [payload.item_id]
    if payload.workspace_id is not None and payload.workspace_id.strip():
        target_ids.append(payload.workspace_id.strip())

    async def _resolve() -> tuple[str, ...]:
        keys = await resolve_project_lock_keys(database=database, target_ids=target_ids)
        return keys

    async with lock_registry.acquire_stable(resolve_keys=_resolve):
        session = database.create_session()
        try:
            items = await upsert_console_item_metadata(session=session, payload=payload)
        finally:
            await session.close()
    result = ConsoleItemMetaListResponse(items=items)
    return result


class ConsoleScheduleApplication:
    """Coordinate workspace schedule persistence and immediate execution triggers."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind the request-scoped database session.

        Args:
            session: Open async console database session.
        Return:
            None.
        """
        self._session = session

    async def list_schedules(self) -> SchedulesResponse:
        """Load persisted workspace schedules ordered newest first.

        Args:
            None.
        Return:
            SchedulesResponse containing all configured schedules.
        """
        schedules = await load_schedules(session=self._session)
        result = SchedulesResponse(schedules=schedules)
        return result

    async def create_schedule(self, *, payload: CreateScheduleRequest) -> SchedulesResponse:
        """Create and persist a new schedule entry.

        Args:
            payload: Validated schedule creation request.
        Return:
            Updated SchedulesResponse.
        """
        result = await create_schedule_entry(session=self._session, payload=payload)
        return result

    async def toggle_schedule(
        self,
        *,
        schedule_id: str,
        payload: ToggleScheduleRequest,
    ) -> SchedulesResponse:
        """Toggle enabled state for a schedule entry.

        Args:
            schedule_id: Target schedule identifier.
            payload: Validated toggle request.
        Return:
            Updated SchedulesResponse.
        """
        result = await toggle_schedule_entry(
            session=self._session,
            schedule_id=schedule_id,
            payload=payload,
        )
        return result

    async def run_schedule_now(
        self,
        *,
        schedule_id: str,
        payload: RunScheduleNowRequest,
    ) -> SchedulesResponse:
        """Admit one manual occurrence for the selected schedule.

        Args:
            schedule_id: Target schedule identifier.
        Return:
            Updated SchedulesResponse with the durable occurrence status.
        """
        result = await run_schedule_now_entry(
            session=self._session,
            schedule_id=schedule_id,
            request_id=payload.request_id,
        )
        return result

    async def delete_schedule(self, *, schedule_id: str) -> SchedulesResponse:
        """Delete one schedule entry by identifier.

        Args:
            schedule_id: Target schedule identifier.
        Return:
            Updated SchedulesResponse.
        """
        result = await delete_schedule_entry(session=self._session, schedule_id=schedule_id)
        return result
