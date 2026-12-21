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
from app.console.application.hub.schedule.console_schedule_continuity_app import (
    extract_discussion_result_summary,
    inject_prior_summary_prefix,
    load_prior_occurrence_context,
    merge_scheduled_skills,
    parse_canonical_non_nil_uuid,
    report_occurrence_transition,
    resolve_scheduled_chat_thread_id,
    validate_optional_workspace_path,
)
from app.console.application.hub.schedule.console_schedule_dag_executor import (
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
    monitor_discussion_until_terminal,
    reconcile_interrupted_schedule_occurrences,
)
from app.console.application.hub.schedule.console_schedule_team_app import (
    apply_live_team_leader_to_chat_request,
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
from app.console.schema.discussion.console_discussion_schema import CreateDiscussionRequest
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
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
    ConsoleCliProviderEnum,
)
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionStatusEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleReportStatusEnum,
)
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings

__all__ = [
    "reconcile_interrupted_schedule_occurrences",
    "spawn_pending_schedule_occurrences",
]

_LOGGER = logging.getLogger(__name__)
_UNCERTAIN_CHAT_CODES = {
    ConsoleChatErrorCodeEnum.CLI_TIMEOUT.value,
    ConsoleChatErrorCodeEnum.CLI_ROUTE_UNAVAILABLE.value,
}


async def _execute_claimed_chat(
    *,
    database: ConsoleDatabase,
    runtime_settings: GatewayRuntimeSettings,
    runner_calling: RunnerCalling,
    orchestration_calling: OrchestrationCalling | None,
    pending: PendingScheduleRun,
    claim_token: str,
    action: ScheduledChatAction,
) -> None:
    """Execute one claimed ScheduledChatAction via heterarchy-runner and record its receipt.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        runtime_settings: Gateway runtime settings containing runner URL and timeouts.
        runner_calling: Authenticated Runner HTTP client.
        orchestration_calling: Optional Orchestration caller for live leader resolution.
        pending: Claimed PendingScheduleRun metadata.
        claim_token: Active occurrence claim UUID string.
        action: Validated ScheduledChatAction payload.
    Return:
        None.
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
    effective_message = inject_prior_summary_prefix(
        base_text=action.request.message,
        prior_summary=run_ctx.prior_summary,
        prior_completed_at_ms=run_ctx.prior_completed_at_ms,
    )
    if run_ctx.safe_mode_tick:
        effective_message = build_safe_mode_tick_prompt(base_text=effective_message)
    if run_ctx.forced_full_audit:
        effective_message = build_forced_full_audit_prompt(base_text=effective_message)
    merged_skills = merge_scheduled_skills(
        base_skills=action.request.attached_skills,
        extra_skills=pending.skill_ids,
    )
    req = action.request
    base_chat_req = ConsoleChatRequest(
        thread_id=effective_thread_id,
        workspace_id=req.workspace_id,
        workspace_name=req.workspace_name,
        workspace_path=req.workspace_path,
        message=effective_message,
        model_id=req.model_id,
        provider=req.provider,
        effect=req.effect,
        fast_mode=req.fast_mode,
        enable_web_search=req.enable_web_search,
        approval_mode=req.approval_mode,
        attached_skills=tuple(merged_skills),
        image_paths=req.image_paths,
    )
    native_target = parse_native_team_target(
        organization_id=run_ctx.organization_id,
        team_id=run_ctx.team_id,
    )
    if native_target is not None:
        if orchestration_calling is None:
            raise ScheduleBlockedPreflightError(
                "Orchestration caller is required for Organization schedule execution"
            )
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
        chat_request = ConsoleChatRequest(
            thread_id=base_chat_req.thread_id,
            workspace_id=base_chat_req.workspace_id,
            workspace_name=base_chat_req.workspace_name,
            workspace_path=base_chat_req.workspace_path,
            message=base_chat_req.message,
            model_id=organizer.model_id,
            provider=ConsoleCliProviderEnum(organizer.provider),
            effect=organizer.effect,
            fast_mode=base_chat_req.fast_mode,
            enable_web_search=base_chat_req.enable_web_search,
            approval_mode=base_chat_req.approval_mode,
            attached_skills=base_chat_req.attached_skills,
            image_paths=base_chat_req.image_paths,
        )
    else:
        chat_request = await apply_live_team_leader_to_chat_request(
            request=base_chat_req,
            workspace_id=pending.workspace_id,
            team_id=run_ctx.team_id,
            orchestration_calling=orchestration_calling,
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
    max_chars = int(ScheduleBudgetEnum.CHAT_RESULT_SUMMARY_MAX_CHARS)
    if (
        status_val == ConsoleChatExecutionStatusEnum.UNAVAILABLE.value
        or code_val in _UNCERTAIN_CHAT_CODES
    ):
        chat_status = ScheduleReportStatusEnum.DISPATCH_UNKNOWN
        chat_error: str | None = code_val or f"Chat outcome is {status_val}"
        chat_summary: str | None = None
    elif status_val == ConsoleChatExecutionStatusEnum.COMPLETED.value and code_val is None:
        chat_status = ScheduleReportStatusEnum.COMPLETED
        chat_error = None
        chat_summary = response.reply.strip()[:max_chars] or None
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
    Return:
        None.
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
    effective_goal = inject_prior_summary_prefix(
        base_text=action.request.goal,
        prior_summary=run_ctx.prior_summary,
        prior_completed_at_ms=run_ctx.prior_completed_at_ms,
    )
    if run_ctx.safe_mode_tick:
        effective_goal = build_safe_mode_tick_prompt(base_text=effective_goal)
    if run_ctx.forced_full_audit:
        effective_goal = build_forced_full_audit_prompt(base_text=effective_goal)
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
        created = await ConsoleDiscussionApplication(
            orchestration_calling=orchestration_calling
        ).create_session(
            request=disc_request,
            global_skill_roots=tuple(runtime_settings.global_skill_roots),
            plugin_skill_roots=tuple(runtime_settings.plugin_skill_roots),
            session=lookup_session,
        )
    await report_occurrence_transition(
        database=database,
        orchestration_calling=orchestration_calling,
        occurrence_id=occurrence_id,
        claim_token=claim_token,
        report_status=ScheduleReportStatusEnum.RUN_CREATED,
        execution_id=created.session_id,
        error=None,
    )
    status_str = str(created.status)
    fail_set = {DiscussionStatusEnum.PARTIAL.value, DiscussionStatusEnum.UNAVAILABLE.value}
    if status_str == DiscussionStatusEnum.COMPLETED.value or status_str in fail_set:
        done = status_str == DiscussionStatusEnum.COMPLETED.value
        rep = ScheduleReportStatusEnum.COMPLETED if done else ScheduleReportStatusEnum.FAILED
        err = None if done else f"Discussion ended as {status_str}"
        summary = extract_discussion_result_summary(session_snapshot=created) if done else None
        await report_occurrence_transition(
            database=database,
            orchestration_calling=orchestration_calling,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            report_status=rep,
            execution_id=created.session_id,
            error=err,
            result_summary=summary,
        )
        return
    reported_running = False
    if status_str == DiscussionStatusEnum.RUNNING.value:
        try:
            await report_occurrence_transition(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.RUNNING,
                execution_id=created.session_id,
                error=None,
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
    )


async def _execute_claimed_occurrence(
    *,
    database: ConsoleDatabase,
    runtime_settings: GatewayRuntimeSettings,
    runner_calling: RunnerCalling | None,
    lock_registry: KeyedProjectLockRegistry | None,
    forge_caller_factory: Callable[[], ForgeCalling] | None,
    orchestration_caller_factory: Callable[[], OrchestrationCalling] | None,
    pending: PendingScheduleRun,
    claim_token: str,
    action: ScheduledAction,
) -> None:
    """Execute one claimed schedule occurrence inside an isolated background asyncio Task.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        runtime_settings: Gateway runtime settings.
        runner_calling: Optional Runner HTTP client for Chat occurrences.
        lock_registry: Optional project lock registry for write DAG occurrences.
        forge_caller_factory: Optional factory creating Forge callers for DAG occurrences.
        orchestration_caller_factory: Optional factory creating Orchestration callers.
        pending: Claimed PendingScheduleRun metadata.
        claim_token: Active occurrence claim UUID string.
        action: Validated ScheduledAction union payload.
    Return:
        None.
    """
    occurrence_id = pending.occurrence.occurrence_id
    calling = orchestration_caller_factory() if orchestration_caller_factory is not None else None
    try:
        if isinstance(action, ScheduledChatAction):
            if runner_calling is None:
                raise ScheduleBlockedPreflightError("Runner caller is not configured")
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
            if calling is None:
                raise ScheduleBlockedPreflightError("Orchestration caller is not configured")
            await _execute_claimed_discussion(
                database=database,
                runtime_settings=runtime_settings,
                orchestration_calling=calling,
                pending=pending,
                claim_token=claim_token,
                action=action,
            )
        elif isinstance(action, ScheduledDagAction):
            if calling is None or forge_caller_factory is None or lock_registry is None:
                raise ScheduleBlockedPreflightError("DAG schedule callers are not configured")
            run_ctx = await load_prior_occurrence_context(
                database=database,
                schedule_id=pending.occurrence.schedule_id,
                current_occurrence_id=occurrence_id,
            )
            effective_prompt = inject_prior_summary_prefix(
                base_text=action.request.prompt,
                prior_summary=run_ctx.prior_summary,
                prior_completed_at_ms=run_ctx.prior_completed_at_ms,
            )
            if run_ctx.safe_mode_tick:
                effective_prompt = build_safe_mode_tick_prompt(base_text=effective_prompt)
            if run_ctx.forced_full_audit:
                effective_prompt = build_forced_full_audit_prompt(base_text=effective_prompt)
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
            )
    except RunnerMcpConfigPendingError as sync_error:
        await report_occurrence_transition(
            database=database,
            orchestration_calling=calling,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            report_status=ScheduleReportStatusEnum.BLOCKED,
            execution_id=None,
            error=sync_error.message,
        )
    except ScheduleBlockedPreflightError as preflight_error:
        await report_occurrence_transition(
            database=database,
            orchestration_calling=calling,
            occurrence_id=occurrence_id,
            claim_token=claim_token,
            report_status=ScheduleReportStatusEnum.BLOCKED,
            execution_id=None,
            error=str(preflight_error),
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
            )


async def spawn_pending_schedule_occurrences(
    *,
    database: ConsoleDatabase,
    daemon_executor_id: UUID,
    runtime_settings: GatewayRuntimeSettings,
    runner_calling: RunnerCalling | None,
    lock_registry: KeyedProjectLockRegistry | None,
    forge_caller_factory: Callable[[], ForgeCalling] | None,
    orchestration_caller_factory: Callable[[], OrchestrationCalling] | None,
    max_to_claim: int,
    active_occurrence_ids: set[str],
) -> dict[str, asyncio.Task[None]]:
    """Claim waiting occurrences up to available concurrency slots and spawn non-blocking Tasks.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        daemon_executor_id: Daemon executor UUID claiming due occurrences.
        runtime_settings: Gateway runtime settings.
        runner_calling: Optional Runner HTTP client.
        lock_registry: Optional project lock registry.
        forge_caller_factory: Optional Forge caller factory.
        orchestration_caller_factory: Optional Orchestration caller factory.
        max_to_claim: Maximum number of occurrences to claim on this tick.
        active_occurrence_ids: Occurrence identifiers already running in background tasks.
    Return:
        Mapping of newly claimed occurrence_id to spawned background asyncio.Task.
    """
    spawned: dict[str, asyncio.Task[None]] = {}
    if max_to_claim <= 0:
        return spawned
    async with database.create_session() as session:
        pending_page = await load_pending_occurrences(
            session=session,
            limit=int(ScheduleBudgetEnum.PENDING_RUN_LIMIT),
        )
    for pending in pending_page.runs:
        if len(spawned) >= max_to_claim:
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
        spawned[occurrence_id] = asyncio.create_task(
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
        )
    return spawned
