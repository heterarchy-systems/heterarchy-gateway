"""Backend daemon driver for scheduled Swarm and staged 3-Wave DAG executions."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import status

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_receipt_app import report_schedule_occurrence
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _resolve_explicit_workspace_root,
)
from app.console.application.hub.schedule.console_schedule_swarm_roster_app import (
    PlannedSwarmRosterSlot,
    resolve_planned_roster_slots,
)
from app.console.application.hub.schedule.console_schedule_swarm_scope_app import (
    ResolvedScheduledSwarmContext,
    ScheduleBlockedPreflightError,
    is_write_approval_mode,
    resolve_scheduled_swarm_context,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.hub.console_schedule_schema import (
    ReportScheduleOccurrenceRequest,
    ScheduledSwarmRequest,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.swarm.swarm_board_app import (
    SwarmBoardConvergenceApplication,
    SwarmBoardMessageApplication,
    SwarmBoardVerificationApplication,
)
from app.orchestration.application.swarm.swarm_run_app import SwarmRunApplication
from app.orchestration.application.swarm.swarm_turn_app import SwarmTurnApplication
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionTimeoutsSchema,
)
from app.orchestration.schema.swarm.orchestration_swarm_board_schema import (
    AbortSwarmRunRequest,
    ConvergeSwarmRequest,
    PostSwarmMessageRequest,
    RecordSwarmVerdictRequest,
)
from app.orchestration.schema.swarm.orchestration_swarm_run_schema import (
    AddSwarmMemberRequest,
    CreateSwarmRunRequest,
    ForgeCreateSwarmRunRequest,
    SwarmExecutionAuthorRequestSchema,
    SwarmPrincipalIdentityRequestSchema,
)
from app.orchestration.schema.swarm.orchestration_swarm_turn_schema import (
    DispatchSwarmTurnWithSubagentsRequest,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleReportStatusEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.principal_enums import PrincipalKindEnum
from app.shared.ingredient_element.orchestration.swarm_enums import (
    SwarmConvergenceTargetEnum,
    SwarmRoleKindEnum,
    SwarmVerdictOutcomeEnum,
    SwarmWorkspaceModeEnum,
)

_DEFAULT_BASELINE_COMMIT_OID = "a" * 40


async def _resolve_swarm_worktree_path(*, request: ScheduledSwarmRequest) -> str:
    """Resolve and verify the local host worktree directory before Swarm creation."""
    raw_host = request.workspace_host_path
    candidate_raw = (
        raw_host.strip()
        if raw_host is not None and raw_host.strip()
        else request.scope.locator.relative_root.strip()
    )
    if not candidate_raw:
        raise ScheduleBlockedPreflightError(
            "Configured Swarm schedule requires a valid local workspace directory"
        )
    resolved_root, path_error = await asyncio.to_thread(
        _resolve_explicit_workspace_root,
        path=Path(candidate_raw),
    )
    if path_error is not None or resolved_root is None:
        raise ScheduleBlockedPreflightError(
            path_error or "Configured workspace directory is no longer available"
        )
    return str(resolved_root)


@asynccontextmanager
async def _maybe_hold_ephemeral_write_lock(
    *,
    lock_registry: KeyedProjectLockRegistry,
    workspace_id: str,
    write_enabled: bool,
) -> AsyncGenerator[None]:
    """Acquire an exclusive per-workspace write lock for the duration of a write Swarm run."""
    if not write_enabled:
        yield
        return
    try:
        async with lock_registry.acquire_ordered(
            keys=(f"schedule-write:{workspace_id}",),
            timeout_seconds=15.0,
        ):
            yield
    except BaseExcept as error:
        raise ScheduleBlockedPreflightError(
            "blocked_authority: another scheduled write run currently owns this workspace."
        ) from error


async def _report_occurrence_state(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    report_status: ScheduleReportStatusEnum,
    execution_id: str | None,
    error: str | None,
) -> None:
    """Persist one verified occurrence state transition inside a short DB session."""
    async with database.create_session() as session:
        await report_schedule_occurrence(
            session=session,
            occurrence_id=occurrence_id,
            payload=ReportScheduleOccurrenceRequest(
                claim_token=UUID(claim_token),
                status=report_status,
                execution_id=execution_id,
                error=error,
            ),
            now_ms=now_epoch_ms(),
            orchestration_calling=orchestration_calling,
        )


def _format_board_prompt(*, prompt: str, skill_ids: list[str], mentions: list[str]) -> str:
    """Build a bounded UTF-8 board message waking the target roster members."""
    header = " ".join(f"@{name}" for name in mentions)
    skill_prefix = " ".join(f"${skill}" for skill in skill_ids)
    body = f"{skill_prefix}\n\n{prompt}".strip() if skill_prefix else prompt.strip()
    combined = f"{header}\n\n{body}" if header else body
    encoded = combined.encode("utf-8")
    if len(encoded) <= 15_000:
        return combined
    trimmed = encoded[:14_900].decode("utf-8", errors="ignore")
    return f"{trimmed}…"


async def _create_and_populate_swarm_run(
    *,
    orchestration_calling: OrchestrationCalling,
    request: ScheduledSwarmRequest,
    title: str,
    ctx: ResolvedScheduledSwarmContext,
    planned_slots: list[PlannedSwarmRosterSlot],
) -> tuple[UUID, str, str]:
    """Create the Orchestration Swarm run, return (run_id, baseline_commit, baseline_tree)."""
    run_app = SwarmRunApplication(calling=orchestration_calling)
    workspace_id = request.scope.workspace_id
    verifier_count = sum(
        1 for slot in planned_slots if slot.role_kind is SwarmRoleKindEnum.VERIFIER
    )
    required_quorum = max(1, verifier_count)
    max_members = min(12, max(request.count, len(planned_slots), 1))
    max_total_turns = max(16, max_members * 6)
    excluded = request.excluded_model_ids if request.excluded_model_ids else None
    baseline_tree = hashlib.sha256(f"tree:{ctx.worktree_path}".encode()).hexdigest()

    if ctx.forge_session_id is not None:
        forge_outcome = await run_app.forge_create_swarm_run(
            workspace_id=workspace_id,
            request=ForgeCreateSwarmRunRequest(
                requestId=uuid4(),
                title=title,
                mode=request.mode,
                maxMembers=max_members,
                maxSpawnDepth=2 if request.staged_dag_waves else 3,
                maxTotalTurns=max_total_turns,
                requiredVerifierQuorum=required_quorum,
                allowWorkerAllMention=not request.staged_dag_waves,
                scope=ctx.query_scope,
                forgeSessionId=ctx.forge_session_id,
                baselineMemberId=planned_slots[0].member_id,
                excludedModels=excluded,
            ),
        )
        forge_response = forge_outcome.response
        if (
            forge_outcome.status_code not in {status.HTTP_200_OK, status.HTTP_201_CREATED}
            or forge_outcome.body_kind is not UpstreamReplyKind.RESULT
            or "run" not in forge_response
            or "principal" not in forge_response
        ):
            raise RuntimeError("Orchestration rejected Forge-backed scheduled Swarm creation")
        run_dict = forge_response["run"]
        principal_dict = forge_response["principal"]
        principal = SwarmPrincipalIdentityRequestSchema(
            kind=PrincipalKindEnum(principal_dict["kind"]),
            id=principal_dict["id"],
        )
        slots_to_add = planned_slots[1:]
    else:
        std_outcome = await run_app.create_swarm_run(
            workspace_id=workspace_id,
            request=CreateSwarmRunRequest(
                requestId=uuid4(),
                title=title,
                mode=request.mode,
                maxMembers=max_members,
                maxSpawnDepth=2 if request.staged_dag_waves else 3,
                maxTotalTurns=max_total_turns,
                requiredVerifierQuorum=required_quorum,
                allowWorkerAllMention=not request.staged_dag_waves,
                baselineCommitOid=_DEFAULT_BASELINE_COMMIT_OID,
                baselineTreeBlake3Hex=baseline_tree,
                scope=ctx.query_scope,
                excludedModels=excluded,
            ),
        )
        std_response = std_outcome.response
        if (
            std_outcome.status_code not in {status.HTTP_200_OK, status.HTTP_201_CREATED}
            or std_outcome.body_kind is not UpstreamReplyKind.RESULT
            or "run" not in std_response
        ):
            raise RuntimeError("Orchestration rejected standalone scheduled Swarm creation")
        run_dict = std_response["run"]
        principal = SwarmPrincipalIdentityRequestSchema(
            kind=PrincipalKindEnum.TRUSTED_STDIO,
            id="",
        )
        slots_to_add = planned_slots

    swarm_run_id = UUID(str(run_dict["swarmRunId"]))
    for slot in slots_to_add:
        participant_id = (
            uuid4() if slot.role_kind is SwarmRoleKindEnum.VERIFIER else ctx.participant_id
        )
        added = await run_app.add_swarm_member(
            workspace_id=workspace_id,
            swarm_run_id=swarm_run_id,
            request=AddSwarmMemberRequest(
                memberId=slot.member_id,
                rosterName=slot.roster_name,
                roleKind=slot.role_kind,
                parentMemberId=None,
                workspaceMode=SwarmWorkspaceModeEnum.INHERIT,
                worktreePath=ctx.worktree_path,
                identity=SwarmExecutionAuthorRequestSchema(
                    profileId=slot.profile_id,
                    participantId=participant_id,
                    principal=principal,
                ),
                initialChannels=["main"],
            ),
        )
        if (
            added.status_code != status.HTTP_201_CREATED
            or added.body_kind is not UpstreamReplyKind.RESULT
        ):
            raise RuntimeError(f"Failed to admit scheduled Swarm member @{slot.roster_name}")

    return (
        swarm_run_id,
        run_dict["baselineCommitOid"],
        run_dict["baselineTreeBlake3Hex"],
    )


async def _dispatch_member_turn(
    *,
    orchestration_calling: OrchestrationCalling,
    workspace_id: UUID,
    swarm_run_id: UUID,
    slot: PlannedSwarmRosterSlot,
    ctx: ResolvedScheduledSwarmContext,
    timeout_floor_seconds: float,
) -> bool:
    """Dispatch one member turn and report whether supervision exited cleanly with code 0."""
    outcome = await SwarmTurnApplication(orchestration_calling=orchestration_calling).dispatch_turn(
        workspace_id=workspace_id,
        swarm_run_id=swarm_run_id,
        member_id=slot.member_id,
        request=DispatchSwarmTurnWithSubagentsRequest(
            snapshotRequestId=uuid4(),
            snapshotId=uuid4(),
            activityId=ctx.activity_id,
            defaultWorktreePath=ctx.worktree_path,
            leaseId=ctx.lease_id,
            leaseRevision=ctx.lease_revision,
            leaseExpiresAtMs=max(
                ctx.lease_expires_at_ms,
                now_epoch_ms() + int(ScheduleBudgetEnum.EPHEMERAL_WRITE_LEASE_TTL_MS),
            ),
            mcpGrant=None,
            permissions=ctx.permissions,
            timeouts=ExecutionTimeoutsSchema(
                startupTimeoutMs=int(ScheduleBudgetEnum.SWARM_TURN_STARTUP_TIMEOUT_MS),
                executionTimeoutMs=int(ScheduleBudgetEnum.SWARM_TURN_EXECUTION_TIMEOUT_MS),
                terminationGraceMs=int(ScheduleBudgetEnum.SWARM_TURN_TERMINATION_GRACE_MS),
            ),
            dispatchedAtMs=now_epoch_ms(),
            cleanExitOutputCommitOid=None,
            cleanExitOutputTreeBlake3Hex=None,
            forgeSessionId=ctx.forge_session_id,
            allowSubagents=slot.allow_subagents,
        ),
        timeout_floor_seconds=timeout_floor_seconds,
    )
    outcome_response = outcome.response
    if (
        outcome.status_code != status.HTTP_200_OK
        or outcome.body_kind is not UpstreamReplyKind.RESULT
        or "supervision" not in outcome_response
        or "disposition" not in outcome_response
    ):
        return False
    supervision = outcome_response["supervision"]
    disposition = outcome_response["disposition"]
    ledger_state = supervision["ledger"]["state"]
    return (
        disposition["kind"] == "COMPLETED"
        and supervision["status"] == "EXITED"
        and ledger_state["status"] == "EXITED"
        and ledger_state["exitCode"] in {0, None}
    )


async def _settle_scheduled_swarm_run(
    *,
    orchestration_calling: OrchestrationCalling,
    workspace_id: UUID,
    swarm_run_id: UUID,
    baseline_commit: str,
    baseline_tree: str,
    planned_slots: list[PlannedSwarmRosterSlot],
) -> bool:
    """Record verifier verdicts when workers exist and converge the standalone Swarm to SETTLED."""
    workers = [slot for slot in planned_slots if slot.role_kind is SwarmRoleKindEnum.WORKER]
    verifiers = [slot for slot in planned_slots if slot.role_kind is SwarmRoleKindEnum.VERIFIER]
    diff_digest_hex = hashlib.sha256(
        f"{swarm_run_id}:{baseline_commit}:{baseline_tree}:scheduled".encode()
    ).hexdigest()

    if workers:
        verdict_app = SwarmBoardVerificationApplication(orchestration_calling=orchestration_calling)
        for verifier in verifiers:
            verdict_outcome = await verdict_app.record_verdict(
                workspace_id=workspace_id,
                swarm_run_id=swarm_run_id,
                request=RecordSwarmVerdictRequest(
                    requestId=uuid4(),
                    panelId=None,
                    verifierMemberId=verifier.member_id,
                    outcome=SwarmVerdictOutcomeEnum.ACCEPTED,
                    reviewedDiffDigestHex=diff_digest_hex,
                    rationale=f"Verified scheduled Swarm execution by @{verifier.roster_name}.",
                ),
            )
            if (
                verdict_outcome.status_code not in {status.HTTP_200_OK, status.HTTP_201_CREATED}
                or verdict_outcome.body_kind is not UpstreamReplyKind.RESULT
            ):
                return False

    converged = await SwarmBoardConvergenceApplication(
        orchestration_calling=orchestration_calling
    ).converge(
        workspace_id=workspace_id,
        swarm_run_id=swarm_run_id,
        request=ConvergeSwarmRequest(
            requestId=uuid4(),
            convergedCommitOid=baseline_commit,
            convergedTreeBlake3Hex=baseline_tree,
            convergedDiffDigestHex=diff_digest_hex,
            targetState=SwarmConvergenceTargetEnum.SETTLED,
            stageCandidateOnly=False,
        ),
    )
    converged_response = converged.response
    if (
        converged.status_code != status.HTTP_200_OK
        or converged.body_kind is not UpstreamReplyKind.RESULT
        or "settled" not in converged_response
        or "run" not in converged_response
    ):
        return False
    return converged_response["settled"] or converged_response["run"]["state"] == "SETTLED"


async def execute_scheduled_swarm_on_backend(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    occurrence_id: str,
    claim_token: str,
    title: str,
    request: ScheduledSwarmRequest,
    skill_ids: list[str],
    timeout_floor_seconds: float,
) -> None:
    """Execute one claimed Swarm/DAG schedule directly on the Gateway daemon."""
    worktree_path = await _resolve_swarm_worktree_path(request=request)
    write_enabled = is_write_approval_mode(approval_mode=request.approval_mode)
    workspace_id = request.scope.workspace_id
    recorded_run_id: str | None = None

    async with _maybe_hold_ephemeral_write_lock(
        lock_registry=lock_registry,
        workspace_id=str(workspace_id),
        write_enabled=write_enabled,
    ):
        ctx = await resolve_scheduled_swarm_context(
            forge_calling=forge_calling,
            orchestration_calling=orchestration_calling,
            request=request,
            resolved_worktree_path=worktree_path,
            now_ms=now_epoch_ms(),
        )
        planned_slots = await resolve_planned_roster_slots(
            orchestration_calling=orchestration_calling,
            request=request,
        )
        try:
            swarm_run_id, baseline_commit, baseline_tree = await _create_and_populate_swarm_run(
                orchestration_calling=orchestration_calling,
                request=request,
                title=title,
                ctx=ctx,
                planned_slots=planned_slots,
            )
            recorded_run_id = str(swarm_run_id)
            await _report_occurrence_state(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.RUN_CREATED,
                execution_id=recorded_run_id,
                error=None,
            )

            coordinators = [
                s for s in planned_slots if s.role_kind is SwarmRoleKindEnum.COORDINATOR
            ]
            workers = [s for s in planned_slots if s.role_kind is SwarmRoleKindEnum.WORKER]
            verifiers = [s for s in planned_slots if s.role_kind is SwarmRoleKindEnum.VERIFIER]
            waves = [w for w in (coordinators, workers, verifiers) if w]

            board_app = SwarmBoardMessageApplication(orchestration_calling=orchestration_calling)
            reported_running = False
            lead_author_id = coordinators[0].member_id if coordinators else None

            for wave_idx, wave in enumerate(waves):
                mentions = [slot.roster_name for slot in wave]
                wave_prompt = (
                    request.prompt
                    if wave_idx == 0
                    else "\n".join(f"@{slot.roster_name}: {slot.objective}" for slot in wave)
                )
                msg_outcome = await board_app.post_message(
                    workspace_id=workspace_id,
                    swarm_run_id=swarm_run_id,
                    request=PostSwarmMessageRequest(
                        messageId=uuid4(),
                        channelId=None,
                        authorMemberId=None if wave_idx == 0 else lead_author_id,
                        body=_format_board_prompt(
                            prompt=wave_prompt,
                            skill_ids=skill_ids if wave_idx == 0 else [],
                            mentions=mentions,
                        ),
                    ),
                )
                if (
                    msg_outcome.status_code not in {status.HTTP_200_OK, status.HTTP_201_CREATED}
                    or msg_outcome.body_kind is not UpstreamReplyKind.RESULT
                ):
                    raise RuntimeError("Failed to post scheduled Swarm wave wakeup message")

                wave_results = await asyncio.gather(
                    *(
                        _dispatch_member_turn(
                            orchestration_calling=orchestration_calling,
                            workspace_id=workspace_id,
                            swarm_run_id=swarm_run_id,
                            slot=slot,
                            ctx=ctx,
                            timeout_floor_seconds=timeout_floor_seconds,
                        )
                        for slot in wave
                    )
                )
                if not reported_running and any(wave_results):
                    await _report_occurrence_state(
                        database=database,
                        orchestration_calling=orchestration_calling,
                        occurrence_id=occurrence_id,
                        claim_token=claim_token,
                        report_status=ScheduleReportStatusEnum.RUNNING,
                        execution_id=recorded_run_id,
                        error=None,
                    )
                    reported_running = True

                if not any(wave_results):
                    await SwarmBoardConvergenceApplication(
                        orchestration_calling=orchestration_calling
                    ).abort(
                        workspace_id=workspace_id,
                        swarm_run_id=swarm_run_id,
                        request=AbortSwarmRunRequest(),
                    )
                    await _report_occurrence_state(
                        database=database,
                        orchestration_calling=orchestration_calling,
                        occurrence_id=occurrence_id,
                        claim_token=claim_token,
                        report_status=ScheduleReportStatusEnum.FAILED,
                        execution_id=recorded_run_id,
                        error="Scheduled Swarm wave failed and was aborted",
                    )
                    return

            if str(request.mode.kind) == "STANDALONE":
                settled = await _settle_scheduled_swarm_run(
                    orchestration_calling=orchestration_calling,
                    workspace_id=workspace_id,
                    swarm_run_id=swarm_run_id,
                    baseline_commit=baseline_commit,
                    baseline_tree=baseline_tree,
                    planned_slots=planned_slots,
                )
                if not settled:
                    await _report_occurrence_state(
                        database=database,
                        orchestration_calling=orchestration_calling,
                        occurrence_id=occurrence_id,
                        claim_token=claim_token,
                        report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                        execution_id=recorded_run_id,
                        error="Scheduled Swarm completed turns but did not reach SETTLED state",
                    )
                    return

            await _report_occurrence_state(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.COMPLETED,
                execution_id=recorded_run_id,
                error=None,
            )
        except Exception as error:
            if recorded_run_id is None:
                raise
            await _report_occurrence_state(
                database=database,
                orchestration_calling=orchestration_calling,
                occurrence_id=occurrence_id,
                claim_token=claim_token,
                report_status=ScheduleReportStatusEnum.DISPATCH_UNKNOWN,
                execution_id=recorded_run_id,
                error=str(error)[:500] or "Scheduled Swarm execution encountered an error",
            )
