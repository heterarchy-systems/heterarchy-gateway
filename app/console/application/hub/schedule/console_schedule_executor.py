"""Backend daemon executor spawning concurrent tasks for scheduled Chat, Discussion, and DAG runs."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.console.application.console_chat_app import run_chat_turn_with_database
from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_receipt_app import claim_schedule_occurrence
from app.console.application.hub.console_scheduled_run_app import load_pending_occurrences
from app.console.application.hub.schedule.console_schedule_call_budget_app import (
    require_schedule_call_budget,
)
from app.console.application.hub.schedule.console_schedule_continuity_app import (
    ScheduledRunContext,
    add_prior_summary,
    bound_result_summary,
    load_prior_occurrence_context,
    merge_scheduled_skills,
    parse_canonical_non_nil_uuid,
    report_occurrence_transition,
    resolve_scheduled_chat_thread_id,
    validate_optional_workspace_path,
)
from app.console.application.hub.schedule.console_schedule_dag_launch_app import (
    execute_scheduled_dag_on_backend,
)
from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ScheduleBlockedPreflightError,
)
from app.console.application.hub.schedule.console_schedule_native_team_app import (
    apply_native_team_roster_to_discussion_request,
    parse_native_team_target,
    resolve_native_team_roster,
)
from app.console.application.hub.schedule.console_schedule_reconciler_app import (
    INTERRUPTED_OCCURRENCE_STATUSES,
    OccurrenceTaskTracker,
    monitor_discussion_until_terminal,
    report_discussion_if_terminal,
)
from app.console.application.hub.schedule.console_schedule_source_app import UNCERTAIN_CHAT_ERRORS
from app.console.application.hub.schedule.console_schedule_team_app import (
    apply_live_team_roster_to_discussion_request,
)
from app.console.application.hub.schedule.liveness.console_schedule_liveness_app import (
    build_safe_mode_tick_prompt,
)
from app.console.application.hub.schedule.liveness.console_schedule_tier0_triage_app import (
    build_forced_full_audit_prompt,
)
from app.console.application.hub.schedule.organizer.console_schedule_organizer_app import (
    resolve_organization_schedule_organizer,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    RunnerMcpConfigPendingError,
)
from app.console.application.runtime.console_runtime_settings_app import load_cli_enabled_map
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.discussion.console_discussion_request_schema import CreateDiscussionRequest
from app.console.schema.hub.console_schedule_schema import (
    ClaimScheduleOccurrenceRequest,
    PendingScheduleRun,
    ScheduledAction,
    ScheduledChatAction,
    ScheduledDagAction,
    ScheduledDiscussionAction,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatExecutionStatusEnum,
    ConsoleCliProviderEnum,
)
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionStatusEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleReportStatusEnum,
)
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings

_LOGGER = logging.getLogger(__name__)


def _build_tick_prompt(
    *, base_text: str, run_ctx: ScheduledRunContext, objective_first: bool
) -> str:
    """Add the prior tick summary, then apply safe-mode and full-audit instructions."""
    prompt = add_prior_summary(
        base_text=base_text,
        prior_summary=run_ctx.prior_summary,
        prior_completed_at_ms=run_ctx.prior_completed_at_ms,
        objective_first=objective_first,
    )
    if run_ctx.safe_mode_tick:
        prompt = build_safe_mode_tick_prompt(base_text=prompt)
    if run_ctx.forced_full_audit:
        prompt = build_forced_full_audit_prompt(base_text=prompt)
    return prompt


async def _execute_claimed_chat(
    *,
    database: ConsoleDatabase,
    runtime_settings: GatewayRuntimeSettings,
    runner_calling: RunnerCalling,
    orchestration_calling: OrchestrationCalling,
    pending: PendingScheduleRun,
    claim_token: str,
    action: ScheduledChatAction,
) -> None:
    """Execute one claimed ScheduledChatAction via heterarchy-runner and record its receipt.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        runtime_settings: Gateway runtime settings containing runner URL and timeouts.
        runner_calling: Authenticated Runner HTTP client.
        orchestration_calling: Authenticated Orchestration caller for live leader resolution.
        pending: Claimed PendingScheduleRun metadata.
        claim_token: Active occurrence claim UUID string.
        action: Validated ScheduledChatAction payload.
    """
    if action.request.workspace_id != pending.workspace_id:
        raise ScheduleBlockedPreflightError("Scheduled chat workspace does not match occurrence")
    await validate_optional_workspace_path(workspace_path=action.request.workspace_path)
    occurrence_id = pending.occurrence.occurrence_id
    run_ctx = await load_prior_occurrence_context(
        database=database,
        schedule_id=pending.occurrence.schedule_id,
        current_occurrence_id=occurrence_id,
    )
    effective_thread_id = resolve_scheduled_chat_thread_id(
        base_thread_id=action.request.thread_id,
        occurrence_id=occurrence_id,
        team_id=run_ctx.team_id,
        cron_expression=run_ctx.cron_expression,
    )
    effective_message = _build_tick_prompt(
        base_text=action.request.message, run_ctx=run_ctx, objective_first=False
    )
    merged_skills = merge_scheduled_skills(
        base_skills=action.request.attached_skills,
        extra_skills=pending.skill_ids,
    )
    req = action.request
    native_target = parse_native_team_target(
        organization_id=run_ctx.organization_id,
        team_id=run_ctx.team_id,
    )
    model_id, provider, effect = req.model_id, req.provider, req.effect
    if native_target is not None:
        async with database.create_session() as cli_session:
            enabled_map = await load_cli_enabled_map(session=cli_session)
        organizer = await resolve_organization_schedule_organizer(
            calling=orchestration_calling,
            organization_id=native_target.organization_id,
            team_id=native_target.team_id,
            requested_organizer_profile_id=run_ctx.organizer_profile_id,
            enabled_map=enabled_map,
            for_preflight=True,
        )
        model_id = organizer.model_id
        provider = ConsoleCliProviderEnum(organizer.provider)
        effect = organizer.effect
    chat_request = ConsoleChatRequest(
        thread_id=effective_thread_id,
        workspace_id=req.workspace_id,
        workspace_name=req.workspace_name,
        workspace_path=req.workspace_path,
        message=effective_message,
        model_id=model_id,
        provider=provider,
        effect=effect,
        fast_mode=req.fast_mode,
        enable_web_search=req.enable_web_search,
        approval_mode=req.approval_mode,
        attached_skills=tuple(merged_skills),
        image_paths=req.image_paths,
    )
    response = await run_chat_turn_with_database(
        database=database,
        request=chat_request,
        runner_calling=runner_calling,
        runner_url=runtime_settings.runner_url,
        default_http_timeout_seconds=runtime_settings.http_timeout_seconds,
        orchestration_calling=orchestration_calling,
    )
    status_val = str(response.execution_status)
    code_val = str(response.error_code) if response.error_code is not None else None
    if (
        status_val == ConsoleChatExecutionStatusEnum.UNAVAILABLE.value
        or code_val in UNCERTAIN_CHAT_ERRORS
    ):
        chat_status = ScheduleReportStatusEnum.DISPATCH_UNKNOWN
        chat_error: str | None = code_val or f"Chat outcome is {status_val}"
        chat_summary: str | None = None
    elif status_val == ConsoleChatExecutionStatusEnum.COMPLETED.value and code_val is None:
        chat_status = ScheduleReportStatusEnum.COMPLETED
        chat_error = None
        chat_summary = bound_result_summary(text=response.reply)
    else:
        chat_status = ScheduleReportStatusEnum.FAILED
        chat_error = code_val or f"Chat ended as {status_val}"
        chat_summary = None
    await report_occurrence_transition(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        report_status=chat_status,
        execution_id=response.turn_id,
        error=chat_error,
        result_summary=chat_summary,
        settlement_quality=None,
    )


async def _execute_claimed_discussion(
    *,
    database: ConsoleDatabase,
    runtime_settings: GatewayRuntimeSettings,
    orchestration_calling: OrchestrationCalling,
    pending: PendingScheduleRun,
    claim_token: str,
    action: ScheduledDiscussionAction,
) -> None:
    """Create and monitor one claimed ScheduledDiscussionAction on Orchestration.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        runtime_settings: Gateway runtime settings containing skill roots.
        orchestration_calling: Authenticated Orchestration caller.
        pending: Claimed PendingScheduleRun metadata.
        claim_token: Active occurrence claim UUID string.
        action: Validated ScheduledDiscussionAction payload.
    """
    if action.request.workspace_id != pending.workspace_id:
        raise ScheduleBlockedPreflightError(
            "Scheduled discussion workspace does not match occurrence"
        )
    await validate_optional_workspace_path(workspace_path=action.request.workspace_path)
    occurrence_id = pending.occurrence.occurrence_id
    run_ctx = await load_prior_occurrence_context(
        database=database,
        schedule_id=pending.occurrence.schedule_id,
        current_occurrence_id=occurrence_id,
    )
    effective_goal = _build_tick_prompt(
        base_text=action.request.goal, run_ctx=run_ctx, objective_first=True
    )
    merged_skills = merge_scheduled_skills(
        base_skills=action.request.attached_skills,
        extra_skills=pending.skill_ids,
    )
    disc_src = action.request
    base_disc_req = CreateDiscussionRequest(
        requestId=str(uuid4()),
        goal=effective_goal,
        presetId=disc_src.preset_id,
        contextPreset=disc_src.context_preset,
        maxRounds=disc_src.max_rounds,
        round1Mode=disc_src.round1_mode,
        models=disc_src.models,
        participants=disc_src.participants,
        moderatorSystemPromptId=disc_src.moderator_system_prompt_id,
        referenceScope=disc_src.reference_scope,
        totalCallBudget=disc_src.total_call_budget,
        maxConcurrency=disc_src.max_concurrency,
        enableWebSearch=disc_src.enable_web_search,
        enableUiMockups=disc_src.enable_ui_mockups,
        attachedSkills=tuple(merged_skills),
        workspaceId=disc_src.workspace_id,
        workspaceName=disc_src.workspace_name,
        workspacePath=disc_src.workspace_path,
        personas=disc_src.personas,
        imagePaths=disc_src.image_paths,
    )
    native_target = parse_native_team_target(
        organization_id=run_ctx.organization_id, team_id=run_ctx.team_id
    )
    if native_target is None:
        disc_request = await apply_live_team_roster_to_discussion_request(
            request=base_disc_req,
            workspace_id=pending.workspace_id,
            team_id=run_ctx.team_id,
            orchestration_calling=orchestration_calling,
        )
    else:
        disc_request = await apply_native_team_roster_to_discussion_request(
            request=base_disc_req,
            target=native_target,
            orchestration_calling=orchestration_calling,
            database=database,
            organizer_profile_id=run_ctx.organizer_profile_id,
        )
    async with database.create_session() as lookup_session:
        try:
            created = await ConsoleDiscussionApplication(
                orchestration_calling=orchestration_calling
            ).create_session(
                request=disc_request,
                global_skill_roots=tuple(runtime_settings.global_skill_roots),
                plugin_skill_roots=tuple(runtime_settings.plugin_skill_roots),
                session=lookup_session,
            )
        except OrchestrationExcept as error:
            if error.code not in ("SEAT_PERSONA_UNAVAILABLE", "INVALID_INPUT"):
                raise
            # Orchestration refused before storing a room, so a retry on the next tick is safe.
            raise ScheduleBlockedPreflightError(error.message) from error
    await report_occurrence_transition(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        report_status=ScheduleReportStatusEnum.RUN_CREATED,
        execution_id=created.session_id,
        error=None,
        result_summary=None,
        settlement_quality=None,
    )
    if await report_discussion_if_terminal(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        snapshot=created,
    ):
        return
    reported_running = False
    if str(created.status) == DiscussionStatusEnum.RUNNING.value:
        try:
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.RUNNING,
                execution_id=created.session_id,
                error=None,
                result_summary=None,
                settlement_quality=None,
            )
            reported_running = True
        except HTTPException:
            reported_running = False
    await monitor_discussion_until_terminal(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        session_id=created.session_id,
        expected_workspace_id=action.request.workspace_id,
        initially_reported_running=reported_running,
        timeout_floor_seconds=runtime_settings.http_timeout_seconds,
        max_tick_duration_seconds=run_ctx.max_tick_duration_seconds,
    )


async def _execute_claimed_occurrence(
    *,
    database: ConsoleDatabase,
    runtime_settings: GatewayRuntimeSettings,
    runner_calling: RunnerCalling,
    lock_registry: KeyedProjectLockRegistry,
    forge_caller_factory: Callable[[], ForgeCalling],
    orchestration_caller_factory: Callable[[], OrchestrationCalling],
    pending: PendingScheduleRun,
    claim_token: str,
    action: ScheduledAction,
) -> None:
    """Execute one claimed schedule occurrence inside an isolated background asyncio Task.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        runtime_settings: Gateway runtime settings.
        runner_calling: Runner HTTP client for Chat occurrences and DAG MCP sync.
        lock_registry: Project lock registry for write DAG occurrences.
        forge_caller_factory: Factory creating Forge callers for DAG occurrences.
        orchestration_caller_factory: Factory creating Orchestration callers.
        pending: Claimed PendingScheduleRun metadata.
        claim_token: Active occurrence claim UUID string.
        action: Validated ScheduledAction union payload.
    """
    occurrence_id = pending.occurrence.occurrence_id
    calling = orchestration_caller_factory()
    try:
        await require_schedule_call_budget(
            database=database,
            orchestration_calling=calling,
            schedule_id=pending.occurrence.schedule_id,
            current_occurrence_id=occurrence_id,
        )
        if isinstance(action, ScheduledChatAction):
            await _execute_claimed_chat(
                database=database,
                runtime_settings=runtime_settings,
                runner_calling=runner_calling,
                orchestration_calling=calling,
                pending=pending,
                claim_token=claim_token,
                action=action,
            )
        elif isinstance(action, ScheduledDiscussionAction):
            await _execute_claimed_discussion(
                database=database,
                runtime_settings=runtime_settings,
                orchestration_calling=calling,
                pending=pending,
                claim_token=claim_token,
                action=action,
            )
        elif isinstance(action, ScheduledDagAction):
            run_ctx = await load_prior_occurrence_context(
                database=database,
                schedule_id=pending.occurrence.schedule_id,
                current_occurrence_id=occurrence_id,
            )
            effective_prompt = _build_tick_prompt(
                base_text=action.request.prompt, run_ctx=run_ctx, objective_first=False
            )
            native_target = parse_native_team_target(
                organization_id=run_ctx.organization_id, team_id=run_ctx.team_id
            )
            if native_target is not None:
                await resolve_native_team_roster(
                    calling=calling,
                    target=native_target,
                    organizer_profile_id=run_ctx.organizer_profile_id,
                )
            team_uuid = parse_canonical_non_nil_uuid(raw_value=run_ctx.team_id)
            await execute_scheduled_dag_on_backend(
                database=database,
                lock_registry=lock_registry,
                forge_calling=forge_caller_factory(),
                orchestration_calling=calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                title=run_ctx.title,
                request=action.request,
                skill_ids=pending.skill_ids,
                timeout_floor_seconds=runtime_settings.http_timeout_seconds,
                organization_id=(
                    native_target.organization_id if native_target is not None else None
                ),
                effective_prompt=effective_prompt,
                team_id=team_uuid,
                organizer_profile_id=run_ctx.organizer_profile_id,
                max_tick_duration_seconds=run_ctx.max_tick_duration_seconds,
                runner_calling=runner_calling,
            )
    except (RunnerMcpConfigPendingError, ScheduleBlockedPreflightError) as blocked:
        await report_occurrence_transition(
            database=database,
            orchestration_calling=calling,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            report_status=ScheduleReportStatusEnum.BLOCKED,
            execution_id=None,
            error=(
                blocked.message
                if isinstance(blocked, RunnerMcpConfigPendingError)
                else str(blocked)
            ),
            result_summary=None,
            settlement_quality=None,
        )
    except asyncio.CancelledError:
        raise
    except Exception as error:
        _LOGGER.exception("Daemon execution failed for schedule occurrence %s", occurrence_id)
        async with database.create_session() as inspect_session:
            current = await inspect_session.get(ScheduledOccurrenceORM, occurrence_id)
            recorded_id = current.execution_id if current is not None else None
            current_status = current.status if current is not None else ""
        if current_status in INTERRUPTED_OCCURRENCE_STATUSES:
            await report_occurrence_transition(
                database=database,
                orchestration_calling=calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                execution_id=recorded_id,
                error=str(error)[:500] or "Daemon schedule execution failed unexpectedly",
                result_summary=None,
                settlement_quality=None,
            )


async def spawn_pending_schedule_occurrences(
    *,
    database: ConsoleDatabase,
    daemon_executor_id: UUID,
    runtime_settings: GatewayRuntimeSettings,
    runner_calling: RunnerCalling,
    lock_registry: KeyedProjectLockRegistry,
    forge_caller_factory: Callable[[], ForgeCalling],
    orchestration_caller_factory: Callable[[], OrchestrationCalling],
    max_to_claim: int,
    active_occurrence_ids: set[str],
    track_task: OccurrenceTaskTracker,
) -> None:
    """Claim waiting occurrences up to available concurrency slots and spawn non-blocking Tasks.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        daemon_executor_id: Daemon executor UUID claiming due occurrences.
        runtime_settings: Gateway runtime settings.
        runner_calling: Pooled Runner HTTP client.
        lock_registry: Canonical project lock registry.
        forge_caller_factory: Factory producing Forge callers.
        orchestration_caller_factory: Factory producing Orchestration callers.
        max_to_claim: Maximum number of occurrences to claim on this tick.
        active_occurrence_ids: Occurrence identifiers already running in background tasks.
        track_task: Receives each execution task as soon as it exists.
    """
    if max_to_claim <= 0:
        return
    claimed_count = 0
    async with database.create_session() as session:
        pending_page = await load_pending_occurrences(
            session=session,
            limit=int(ScheduleBudgetEnum.PENDING_RUN_LIMIT),
            now_ms=now_epoch_ms(),
        )
    for pending in pending_page.runs:
        if claimed_count >= max_to_claim:
            break
        occurrence_id = pending.occurrence.occurrence_id
        if occurrence_id in active_occurrence_ids:
            continue
        async with database.create_session() as session:
            claim = await claim_schedule_occurrence(
                session=session,
                occurrence_id=occurrence_id,
                payload=ClaimScheduleOccurrenceRequest(executor_id=daemon_executor_id),
                now_ms=now_epoch_ms(),
            )
        if not claim.claimed or claim.claim_token is None or claim.action is None:
            continue
        claimed_count += 1
        track_task(
            occurrence_id,
            asyncio.create_task(
                _execute_claimed_occurrence(
                    database=database,
                    runtime_settings=runtime_settings,
                    runner_calling=runner_calling,
                    lock_registry=lock_registry,
                    forge_caller_factory=forge_caller_factory,
                    orchestration_caller_factory=orchestration_caller_factory,
                    pending=pending,
                    claim_token=claim.claim_token,
                    action=claim.action,
                ),
                name=f"schedule-occ-{occurrence_id}",
            ),
        )
