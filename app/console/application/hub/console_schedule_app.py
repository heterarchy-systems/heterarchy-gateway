"""Console Hub schedule persistence and metadata coordination."""

from uuid import UUID, uuid4

from pydantic import TypeAdapter
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import resolve_project_lock_keys
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_scheduled_run_app import (
    clear_prelaunch_unresolved_occurrences,
    create_manual_occurrence,
)
from app.console.application.hub.schedule.console_schedule_approval_app import (
    ScheduleApprovalPolicy,
    update_schedule_entry,
)
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _prompt_text,
    _trigger_values,
    _validate_action_workspace,
    prepare_schedule_intent,
    require_schedule_organization_in_project,
    resolve_schedule_team_target,
)
from app.console.application.hub.schedule.console_schedule_projection_app import (
    load_schedules_for_response,
)
from app.console.application.hub.schedule.liveness.console_schedule_liveness_app import (
    validate_max_tick_duration,
)
from app.console.application.hub.schedule.liveness.console_schedule_tier0_triage_app import (
    merge_tier0_state_json,
)
from app.console.application.hub.schedule.organizer.console_schedule_organizer_app import (
    ResolvedScheduleOrganizer,
    bind_organizer_model_onto_action,
    resolve_organization_schedule_organizer,
    resolve_standalone_schedule_organizer,
)
from app.console.application.runtime.console_runtime_settings_app import load_cli_enabled_map
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import (
    ConsoleItemMetaORM,
    ScheduledOccurrenceORM,
    ScheduleORM,
)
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
    ScheduleTrigger,
    ToggleScheduleRequest,
    UpdateScheduleRequest,
)
from app.console.utils.schedule_time_utils import next_cron_run_at_ms
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ConsoleExecutionModeEnum,
    ConsoleHubBudgetEnum,
    ConsoleItemKindEnum,
    ScheduleApprovalStateEnum,
    ScheduleCreatorKindEnum,
)


async def load_schedules(*, session: AsyncSession) -> list[ScheduledJobItem]:
    """Load schedules and their latest durable occurrence projections.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of ScheduledJobItem entries.
    """
    result = await load_schedules_for_response(session=session)
    return result


async def create_schedule_entry(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    payload: CreateScheduleRequest,
) -> SchedulesResponse:
    """Persist one explicit trigger/action schedule intent.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller for the Organization check.
        payload: Validated schedule creation request.
    Return:
        SchedulesResponse containing refreshed schedules.
    """
    _validate_action_workspace(action=payload.action, workspace_id=payload.workspace_id)
    team_target = resolve_schedule_team_target(
        team_id=payload.team_id, organization_id=payload.organization_id
    )
    await require_schedule_organization_in_project(
        orchestration_calling=orchestration_calling,
        workspace_id=payload.workspace_id,
        organization_id=team_target.organization_id,
    )
    enabled_map = await load_cli_enabled_map(session=session)
    resolved_organizer: ResolvedScheduleOrganizer | None = None
    effective_action = payload.action
    cleaned_org_pid = (
        payload.organizer_profile_id.strip()
        if payload.organizer_profile_id is not None and payload.organizer_profile_id.strip()
        else None
    )
    if cleaned_org_pid is not None:
        if team_target.organization_id is not None and team_target.team_id is not None:
            resolved_organizer = await resolve_organization_schedule_organizer(
                calling=orchestration_calling,
                organization_id=UUID(team_target.organization_id),
                team_id=UUID(team_target.team_id),
                requested_organizer_profile_id=cleaned_org_pid,
                enabled_map=enabled_map,
                for_preflight=False,
            )
        else:
            _, resolved_organizer = await resolve_standalone_schedule_organizer(
                calling=orchestration_calling,
                requested_organizer_profile_id=cleaned_org_pid,
                explicit_provider=None,
                explicit_model_id=None,
                explicit_effect=None,
                enabled_map=enabled_map,
            )
        if resolved_organizer is not None:
            effective_action = bind_organizer_model_onto_action(
                action=effective_action,
                organizer=resolved_organizer,
            )
    now_ms = now_epoch_ms()
    existing = await load_schedules(session=session)
    created_at_ms = next_monotonic_epoch_ms(
        base_ms=now_ms,
        existing_timestamps=[item.created_at_ms for item in existing],
    )
    _, cron_expression, _, _, default_frequency_label = _trigger_values(trigger=payload.trigger)
    validate_max_tick_duration(
        trigger=payload.trigger,
        max_tick_duration_seconds=payload.max_tick_duration_seconds,
    )
    frequency_label = (
        payload.frequency_label.strip()
        if payload.frequency_label is not None and payload.frequency_label.strip()
        else default_frequency_label
    )
    prepared = await prepare_schedule_intent(
        session=session,
        trigger=payload.trigger,
        action=effective_action,
        skill_package_id=payload.skill_package_id,
        now_ms=now_ms,
    )
    creator_kind = ScheduleCreatorKindEnum(str(payload.created_by_kind))
    approval = ScheduleApprovalPolicy.evaluate(
        created_by_kind=creator_kind,
        trigger=payload.trigger,
        action=effective_action,
        requires_ceo_approval=payload.requires_ceo_approval,
        escalation_reason=payload.escalation_reason,
        now_ms=now_ms,
    )
    next_run_at_ms = prepared.next_run_at_ms if approval.enabled else None
    schedule_id = f"sched-{uuid4().hex[: int(ConsoleHubBudgetEnum.SCHEDULE_ID_HEX_LENGTH)]}"
    session.add(
        ScheduleORM(
            schedule_id=schedule_id,
            title=payload.title.strip(),
            workspace_id=payload.workspace_id.strip() if payload.workspace_id else None,
            workspace_name=payload.workspace_name.strip(),
            prompt_text=_prompt_text(action=effective_action).strip(),
            cron_expression=cron_expression,
            frequency_label=frequency_label,
            skill_package_id=payload.skill_package_id,
            enabled=approval.enabled,
            last_run_at_ms=None,
            last_run_status=None,
            created_at_ms=created_at_ms,
            updated_at_ms=created_at_ms,
            team_id=team_target.team_id,
            team_name=(
                payload.team_name.strip()
                if payload.team_name is not None and payload.team_name.strip()
                else None
            ),
            organization_id=team_target.organization_id,
            organizer_profile_id=(
                str(resolved_organizer.profile_id) if resolved_organizer is not None else None
            ),
            organizer_name=(
                resolved_organizer.display_name if resolved_organizer is not None else None
            ),
            organizer_role=(resolved_organizer.role if resolved_organizer is not None else None),
            created_by_kind=creator_kind.value,
            source_session_id=(
                payload.source_session_id.strip()
                if payload.source_session_id is not None and payload.source_session_id.strip()
                else None
            ),
            approval_state=approval.approval_state.value,
            escalation_reason=approval.escalation_reason,
            inject_prior_summary=payload.inject_prior_summary,
            trigger_json=prepared.trigger_json,
            action_json=prepared.action_json,
            skill_ids_json=list(prepared.skill_ids_json),
            package_skill_ids_json=list(prepared.package_skill_ids_json),
            next_run_at_ms=next_run_at_ms,
            admission_revision=1,
            on_parked=str(payload.on_parked),
            last_healthy_at_ms=None,
            deadman_alerted_at_ms=None,
            consecutive_failures=0,
            consecutive_degraded_count=0,
            max_consecutive_failures=payload.max_consecutive_failures,
            circuit_open_at_ms=None,
            max_tick_duration_seconds=payload.max_tick_duration_seconds,
            forced_full_audit_every_k=payload.forced_full_audit_every_k,
            tier0_tick_count=0,
            tier0_scout_miss_count=0,
            tier0_state_json=merge_tier0_state_json(
                existing=None,
                thresholds_bps=(
                    payload.tier0_thresholds_bps.model_dump(by_alias=True)
                    if payload.tier0_thresholds_bps is not None
                    else None
                ),
                incoming_state=payload.tier0_state,
            ),
        )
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
    """Toggle whether future schedule occurrences may be admitted.

    Args:
        session: Open async console database session.
        schedule_id: Target schedule identifier.
        payload: Validated schedule toggle request.
    Return:
        SchedulesResponse containing refreshed schedules.
    """
    row = await session.get(ScheduleORM, schedule_id)
    has_intent = row is not None and row.trigger_json is not None and row.action_json is not None
    if payload.enabled and not has_intent:
        raise console_conflict_error(
            message="Legacy schedule intent is inactive and must be recreated"
        )
    if (
        payload.enabled
        and row is not None
        and row.approval_state != ScheduleApprovalStateEnum.APPROVED.value
    ):
        raise console_conflict_error(
            message="CEO 결재가 필요한 스케줄입니다. 승인 API를 통해 활성화하세요"
        )
    if row is not None:
        now_ms = now_epoch_ms()
        next_run_at_ms = row.next_run_at_ms
        if payload.enabled and row.trigger_json is not None:
            trigger = TypeAdapter(ScheduleTrigger).validate_json(row.trigger_json)
            if trigger.kind == "cron" and (next_run_at_ms is None or next_run_at_ms <= now_ms):
                next_run_at_ms = next_cron_run_at_ms(
                    expression=trigger.cron_expression,
                    timezone=trigger.timezone,
                    after_ms=now_ms,
                )
        if payload.enabled:
            await clear_prelaunch_unresolved_occurrences(
                session=session,
                schedule_id=schedule_id,
                now_ms=now_ms,
            )
            await session.execute(
                update(ScheduleORM)
                .where(ScheduleORM.schedule_id == schedule_id)
                .values(
                    enabled=payload.enabled,
                    next_run_at_ms=next_run_at_ms,
                    last_healthy_at_ms=now_ms,
                    deadman_alerted_at_ms=None,
                    updated_at_ms=now_ms,
                    admission_revision=ScheduleORM.admission_revision + 1,
                )
                .execution_options(synchronize_session=False)
            )
        else:
            await session.execute(
                update(ScheduleORM)
                .where(ScheduleORM.schedule_id == schedule_id)
                .values(
                    enabled=payload.enabled,
                    next_run_at_ms=next_run_at_ms,
                    updated_at_ms=now_ms,
                    admission_revision=ScheduleORM.admission_revision + 1,
                )
                .execution_options(synchronize_session=False)
            )
        await session.commit()
    result = SchedulesResponse(schedules=await load_schedules(session=session))
    return result


async def run_schedule_now_entry(
    *,
    session: AsyncSession,
    schedule_id: str,
    request_id: UUID,
) -> SchedulesResponse:
    """Admit a real local desktop occurrence using a stable manual request identity.

    Args:
        session: Open async console database session.
        schedule_id: Target schedule identifier.
        request_id: Idempotent manual run request UUID.
    Return:
        SchedulesResponse containing refreshed schedules and latest occurrence.
    """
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
    """Remove a schedule and its dependent occurrence rows atomically.

    Args:
        session: Open async console database session.
        schedule_id: Target schedule identifier.
    Return:
        SchedulesResponse containing remaining schedules.
    """
    row = await session.get(ScheduleORM, schedule_id)
    deleted_occurrences = list(
        await session.scalars(
            delete(ScheduledOccurrenceORM)
            .where(ScheduledOccurrenceORM.schedule_id == schedule_id)
            .returning(ScheduledOccurrenceORM.occurrence_id)
        )
    )
    if row is not None:
        await session.delete(row)
    if row is not None or deleted_occurrences:
        await session.commit()
    result = SchedulesResponse(schedules=await load_schedules(session=session))
    return result


async def read_schedule_items(*, session: AsyncSession) -> list[ScheduledJobItem]:
    """Public reader for the read-only Console schedule projection.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of ScheduledJobItem entries.
    """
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
    """Validate item_kind and execution_mode vocabularies before persisting metadata.

    Args:
        payload: Item metadata upsert request to check.
    Return:
        None.
    """
    valid_kinds = {kind.value for kind in ConsoleItemKindEnum}
    if payload.item_kind not in valid_kinds:
        raise console_invalid_error(message="item_kind must be thread, dag, or workspace")
    if payload.execution_mode is not None:
        cleaned_mode = payload.execution_mode.strip()
        valid_modes = {mode.value for mode in ConsoleExecutionModeEnum}
        if cleaned_mode and cleaned_mode not in valid_modes:
            raise console_invalid_error(message="execution_mode must be dag or chat")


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
        """Resolve ordered project lock keys for stable workspace metadata mutation.

        Args:
            None.
        Return:
            Ordered lock key tuple for target workspace identifiers.
        """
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

    async def create_schedule(
        self,
        *,
        orchestration_calling: OrchestrationCalling,
        payload: CreateScheduleRequest,
    ) -> SchedulesResponse:
        """Create and persist a new schedule entry.

        Args:
            orchestration_calling: Request-scoped Orchestration caller for the Organization check.
            payload: Validated schedule creation request.
        Return:
            Updated SchedulesResponse.
        """
        result = await create_schedule_entry(
            session=self._session,
            orchestration_calling=orchestration_calling,
            payload=payload,
        )
        return result

    async def update_schedule(
        self,
        *,
        orchestration_calling: OrchestrationCalling,
        schedule_id: str,
        payload: UpdateScheduleRequest,
    ) -> SchedulesResponse:
        """Replace mutable schedule settings on an existing schedule entry.

        Args:
            orchestration_calling: Request-scoped Orchestration caller for the Organization check.
            schedule_id: Target schedule identifier.
            payload: Validated schedule update request.
        Return:
            Updated SchedulesResponse.
        """
        result = await update_schedule_entry(
            session=self._session,
            orchestration_calling=orchestration_calling,
            schedule_id=schedule_id,
            payload=payload,
        )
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
            payload: Manual schedule execution request carrying request_id.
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
