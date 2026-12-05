"""Console BFF Swarm launch preflight application orchestrating Forge, Orchestration, and CLI checks."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_cli_app import ConsoleCliApplication
from app.console.application.swarm.console_swarm_context_app import (
    assert_no_conflicting_forge_lease,
    expected_forge_locator,
    verify_forge_workspace_scope,
    verify_or_register_orchestration_scope,
    verify_pinned_forge_lease,
)
from app.console.exceptions.console_exceptions import ConsoleSwarmPreflightError
from app.console.schema.swarm.console_swarm_schema import (
    ConsoleDagTargetSchema,
    ConsoleLaunchAgentSlotSchema,
    ConsoleLaunchSwarmRequest,
    ConsoleLaunchSwarmResponse,
    ConsoleRegisteredScopeInputSchema,
)
from app.console.utils.time_utils import now_epoch_ms
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandSuccessEnvelopeDto
from app.forge.schema.dag.forge_dag_schema import (
    ForgeDagCurrentFoundResult,
    ForgeDagCurrentResult,
    ForgeDagReadCurrentRequest,
)
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.orchestration.application.swarm.swarm_driver_app import SwarmDriverApplication
from app.orchestration.exceptions.orchestration_exceptions import OrchestrationBackendErrorResponse
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.orchestration.schema.swarm.orchestration_swarm_driver_schema import (
    LaunchAutonomousSwarmRequest,
    LaunchAutonomousSwarmResponse,
    LaunchSwarmAgentSlotSchema,
)
from app.orchestration.schema.swarm.orchestration_swarm_run_schema import (
    SwarmRunModeRequestSchema,
)
from app.orchestration.schema.swarm.orchestration_swarm_state_schema import (
    DagNodeHybridTargetSchema,
)
from app.orchestration.schema.types.swarm_types import (
    parse_canonical_swarm_uuid,
    parse_non_zero_digest_hex,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.forge.forge_enums import (
    DagNodeLifecycleEnum,
    ForgeCommandOpEnum,
)
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CliLoginStateEnum,
    ScheduleComposerRoleEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.ingredient_element.orchestration.swarm_enums import (
    SwarmExecutionStyleEnum,
    SwarmLaunchSlotProviderEnum,
    SwarmLaunchSlotRoleEnum,
    SwarmRunModeEnum,
)
from app.shared.redis.redis_store import RedisCacheStore


@dataclass(frozen=True, slots=True, kw_only=True)
class _ResolvedRosterPlan:
    """Mapped launch slots, coordinator credentials, and required CLI providers."""

    effective_count: int
    coordinator_provider: CliEngineEnum
    coordinator_model_id: str
    coordinator_effect: str
    launch_slots: list[LaunchSwarmAgentSlotSchema] | None
    required_providers: tuple[str, ...]


def _deterministic_sub_request_id(*, namespace_label: str, request_id: UUID) -> UUID:
    """Derive a stable UUIDv5 sub-request identifier from the client idempotency key.

    Args:
        namespace_label: Distinct sub-operation prefix.
        request_id: Client-supplied canonical idempotency UUID.
    Return:
        Deterministic UUIDv5 safe for idempotent replays.
    """
    result = uuid5(NAMESPACE_URL, f"{namespace_label}:{request_id}")
    return result


def _is_console_write_approval_mode(
    *,
    approval_mode: ConsoleChatApprovalModeEnum | None,
) -> bool:
    """Report whether interactive Console Swarm launch requires write authority.

    Args:
        approval_mode: Optional normalized CLI approval mode.
    Return:
        True for write/default modes, False only for explicit read-only modes.
    """
    result = approval_mode != ConsoleChatApprovalModeEnum.READ_ONLY
    return result


def _resolve_console_permissions(
    *,
    approval_mode: ConsoleChatApprovalModeEnum | None,
) -> ExecutionPermissionsSchema:
    """Map Console launch approval mode to explicit CLI execution permission flags.

    Args:
        approval_mode: Optional normalized CLI approval mode.
    Return:
        Validated ExecutionPermissionsSchema matching composer approval semantics.
    """
    if approval_mode == ConsoleChatApprovalModeEnum.FULL_ACCESS:
        return ExecutionPermissionsSchema(
            allowWorkspaceWrite=True,
            allowLocalShell=True,
            allowNetwork=True,
        )
    if approval_mode == ConsoleChatApprovalModeEnum.READ_ONLY:
        return ExecutionPermissionsSchema(
            allowWorkspaceWrite=False,
            allowLocalShell=False,
            allowNetwork=False,
        )
    return ExecutionPermissionsSchema(
        allowWorkspaceWrite=True,
        allowLocalShell=True,
        allowNetwork=False,
    )


def _assert_client_registered_scope_current(
    *,
    registered_scope: ConsoleRegisteredScopeInputSchema,
    scope: ForgeWorkspaceScope,
) -> None:
    """Reject stale or inactive client-observed registeredScope snapshots when authority is pinned.

    Args:
        registered_scope: Client-supplied Orchestration scope snapshot.
        scope: Declared Forge workspace scope.
    Return:
        None when the observed snapshot matches the declared Forge scope.
    """
    expected_locator = expected_forge_locator(scope=scope)
    matches = (
        registered_scope.active
        and registered_scope.workspace_id == scope.workspace_id
        and registered_scope.location_id == scope.locator.location_id
        and registered_scope.location_revision == scope.locator.expected_revision
        and registered_scope.workspace_revision == scope.workspace_revision
        and registered_scope.locator == expected_locator
    )
    if not matches:
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="SCOPE_STALE",
            message="Registered workspace scope is stale or inactive; refresh workspace scope.",
            retryable=False,
        )


async def _verify_scope_and_lease(
    *,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    workspace_id: UUID,
    request: ConsoleLaunchSwarmRequest,
    now_ms: int,
) -> tuple[WorkspaceQueryScopeSchema, UUID | None, UUID]:
    """Execute Steps 1-3: scope path check, Forge/Orchestration scope verification, and lease check.

    Args:
        forge_calling: Request-scoped Forge caller.
        orchestration_calling: Request-scoped Orchestration caller.
        workspace_id: Workspace UUID from the HTTP path.
        request: Validated Console Swarm launch request.
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Tuple ``(query_scope, forge_session_id, participant_id)``.
    """
    if request.scope.workspace_id != workspace_id:
        raise BaseExcept(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_WORKSPACE_SCOPE",
            message="Request scope workspace_id does not match URL workspace_id.",
            retryable=False,
        )
    if request.authority is not None and request.registered_scope is not None:
        _assert_client_registered_scope_current(
            registered_scope=request.registered_scope,
            scope=request.scope,
        )
    try:
        locator = await verify_forge_workspace_scope(
            forge_calling=forge_calling,
            scope=request.scope,
            location_request_id=_deterministic_sub_request_id(
                namespace_label="console-swarm-location",
                request_id=request.request_id,
            ),
            workspace_request_id=_deterministic_sub_request_id(
                namespace_label="console-swarm-workspace",
                request_id=request.request_id,
            ),
        )
        expected_revision = (
            request.registered_scope.revision
            if request.authority is not None and request.registered_scope is not None
            else None
        )
        query_scope = await verify_or_register_orchestration_scope(
            orchestration_calling=orchestration_calling,
            scope=request.scope,
            locator=locator,
            allow_register=(request.authority is None),
            register_request_id=_deterministic_sub_request_id(
                namespace_label="console-swarm-scope",
                request_id=request.request_id,
            ),
            expected_registered_revision=expected_revision,
        )
        if request.authority is not None:
            pinned = await verify_pinned_forge_lease(
                forge_calling=forge_calling,
                scope=request.scope,
                writer_lease_id=request.authority.writer_lease_id,
                expected_lease_revision=request.authority.expected_lease_revision,
                now_ms=now_ms,
                request_id=_deterministic_sub_request_id(
                    namespace_label="console-swarm-lease",
                    request_id=request.request_id,
                ),
            )
            return (query_scope, pinned.forge_session_id, request.authority.participant_id)
        if _is_console_write_approval_mode(approval_mode=request.approval_mode):
            await assert_no_conflicting_forge_lease(
                forge_calling=forge_calling,
                scope=request.scope,
                locator=locator,
                now_ms=now_ms,
                request_id=_deterministic_sub_request_id(
                    namespace_label="console-swarm-activities",
                    request_id=request.request_id,
                ),
            )
    except ConsoleSwarmPreflightError as error:
        raise BaseExcept(
            status_code=error.status_code,
            code=error.code,
            message=error.message,
            retryable=False,
        ) from error

    participant_id = _deterministic_sub_request_id(
        namespace_label="console-swarm-participant",
        request_id=request.request_id,
    )
    return (query_scope, None, participant_id)


def _parse_required_manifest_digest(*, raw_digest: str | None) -> str:
    """Require a real non-zero 64-character lowercase hexadecimal manifest digest.

    Args:
        raw_digest: Optional client-supplied BLAKE3 manifest digest string.
    Return:
        Validated 64-character lowercase hexadecimal digest string.
    """
    if raw_digest is None:
        raise BaseExcept(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_MANIFEST_DIGEST",
            message=(
                "DAG target launch requires a non-zero 64-character lowercase hexadecimal "
                "declaredWriteManifestBlake3Hex."
            ),
            retryable=False,
        )
    try:
        validated = parse_non_zero_digest_hex(value=raw_digest.strip())
    except ValueError as error:
        raise BaseExcept(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_MANIFEST_DIGEST",
            message=(
                "declaredWriteManifestBlake3Hex must be a non-zero 64-character lowercase "
                "hexadecimal digest."
            ),
            retryable=False,
        ) from error
    return validated


def _parse_non_nil_dag_uuid(*, raw_value: str, field_name: str) -> UUID:
    """Parse a canonical non-nil UUID from a DAG target field.

    Args:
        raw_value: Trimmed UUID text.
        field_name: Wire field label for error reporting.
    Return:
        Validated non-nil canonical UUID.
    """
    try:
        parsed = parse_canonical_swarm_uuid(value=raw_value)
    except ValueError as error:
        raise BaseExcept(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_DAG_TARGET",
            message=f"{field_name} must be a canonical non-nil UUID.",
            retryable=False,
        ) from error
    if parsed.int == 0:
        raise BaseExcept(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="INVALID_DAG_TARGET",
            message=f"{field_name} must be a canonical non-nil UUID.",
            retryable=False,
        )
    return parsed


async def _resolve_launch_mode(
    *,
    forge_calling: ForgeCalling,
    scope: ForgeWorkspaceScope,
    request_id: UUID,
    dag_target: ConsoleDagTargetSchema | None,
    explicit_mode: SwarmRunModeRequestSchema | None,
) -> SwarmRunModeRequestSchema:
    """Resolve Step 4 fail-closed DAG target mode or fall back to explicit/standalone mode.

    Args:
        forge_calling: Authenticated Forge command caller.
        scope: Verified Forge workspace scope.
        request_id: Client idempotency request UUID.
        dag_target: Optional client-selected DAG target.
        explicit_mode: Optional explicit SwarmRunModeRequestSchema when dagTarget is absent.
    Return:
        Validated SwarmRunModeRequestSchema ready for Orchestration launch.
    """
    if dag_target is None or not dag_target.goal_id.strip():
        if explicit_mode is not None:
            return explicit_mode
        return SwarmRunModeRequestSchema(kind=SwarmRunModeEnum.STANDALONE, hybridTarget=None)

    manifest_digest = _parse_required_manifest_digest(
        raw_digest=dag_target.declared_write_manifest_blake3_hex
    )
    goal_uuid = _parse_non_nil_dag_uuid(
        raw_value=dag_target.goal_id.strip(),
        field_name="dagTarget.goalId",
    )
    requested_node_uuid = (
        _parse_non_nil_dag_uuid(
            raw_value=dag_target.node_id.strip(),
            field_name="dagTarget.nodeId",
        )
        if dag_target.node_id is not None and dag_target.node_id.strip()
        else None
    )
    dag_request = ForgeDagReadCurrentRequest.model_validate(
        {
            "forge_api": 1,
            "request_id": _deterministic_sub_request_id(
                namespace_label="console-swarm-dag",
                request_id=request_id,
            ),
            "op": ForgeCommandOpEnum.DAG_READ_CURRENT,
            "payload": {
                "scope": scope,
                "goal_id": goal_uuid,
            },
        }
    )
    dag_outcome = await ForgeWorkspaceApplication(forge_calling=forge_calling).read_current_dag(
        request=dag_request
    )
    if not isinstance(dag_outcome.response, ForgeCommandSuccessEnvelopeDto):
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="DAG_NODE_NOT_ACTIVE",
            message="Unable to read current Forge DAG revision for the requested goal.",
            retryable=False,
        )
    dag_root = ForgeDagCurrentResult.model_validate(dag_outcome.response.result).root
    if not isinstance(dag_root, ForgeDagCurrentFoundResult):
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="DAG_NODE_NOT_ACTIVE",
            message="No stored DAG revision was found for the requested goal.",
            retryable=False,
        )
    matched_node = (
        next(
            (
                node
                for node in dag_root.nodes
                if node.node_id == requested_node_uuid
                and node.lifecycle == DagNodeLifecycleEnum.ACTIVE
            ),
            None,
        )
        if requested_node_uuid is not None
        else next(
            (node for node in dag_root.nodes if node.lifecycle == DagNodeLifecycleEnum.ACTIVE),
            None,
        )
    )
    if matched_node is None:
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="DAG_NODE_NOT_ACTIVE",
            message="No active DAG node matches the requested target.",
            retryable=False,
        )
    return SwarmRunModeRequestSchema(
        kind=SwarmRunModeEnum.DAG_NODE_HYBRID,
        hybridTarget=DagNodeHybridTargetSchema(
            goalId=goal_uuid,
            dagRevision=dag_root.dag_revision,
            nodeId=matched_node.node_id,
            declaredWriteManifestBlake3Hex=manifest_digest,
        ),
    )


def _map_console_slots(
    *,
    slots: list[ConsoleLaunchAgentSlotSchema],
) -> list[LaunchSwarmAgentSlotSchema]:
    """Map composer agent slots to Orchestration slots without model catalog fallback.

    Args:
        slots: Client-supplied composer agent slots.
    Return:
        Ordered LaunchSwarmAgentSlotSchema list preserving models and writeFiles untouched.
    """
    explicit_coordinator_present = any(
        slot.role == ScheduleComposerRoleEnum.COORDINATOR for slot in slots
    )
    leader_promoted = False
    mapped: list[LaunchSwarmAgentSlotSchema] = []
    for slot in slots:
        if slot.role == ScheduleComposerRoleEnum.LEADER_CANDIDATE:
            if not explicit_coordinator_present and not leader_promoted:
                mapped_role = SwarmLaunchSlotRoleEnum.COORDINATOR
                leader_promoted = True
            else:
                mapped_role = SwarmLaunchSlotRoleEnum.WORKER
        else:
            mapped_role = SwarmLaunchSlotRoleEnum(str(slot.role))
        cleaned_objective = (slot.objective.strip() if slot.objective is not None else "") or None
        cleaned_write_files = (
            [entry.strip() for entry in slot.write_files if entry.strip()]
            if slot.write_files is not None
            else None
        )
        normalized_write_files = cleaned_write_files if cleaned_write_files else None
        mapped.append(
            LaunchSwarmAgentSlotSchema(
                role=mapped_role,
                provider=slot.provider,
                modelId=slot.model_id,
                effect=slot.effect,
                objective=cleaned_objective,
                allowSubagents=slot.allow_subagents,
                writeFiles=normalized_write_files,
            )
        )
    return mapped


def _resolve_roster_plan(*, request: ConsoleLaunchSwarmRequest) -> _ResolvedRosterPlan:
    """Compute effective roster size, mapped slots, coordinator spec, and required CLI providers.

    Args:
        request: Validated Console Swarm launch request.
    Return:
        Immutable _ResolvedRosterPlan without performing model catalog substitution.
    """
    slots = request.agent_slots
    if not slots:
        return _ResolvedRosterPlan(
            effective_count=request.count,
            coordinator_provider=CliEngineEnum(request.provider),
            coordinator_model_id=request.model_id,
            coordinator_effect=request.effect,
            launch_slots=None,
            required_providers=(str(request.provider),),
        )
    mapped_slots = _map_console_slots(slots=slots)
    effective_count = len(mapped_slots) if not request.autonomous_coordinator else request.count
    coord_slot = next(
        (slot for slot in mapped_slots if slot.role == SwarmLaunchSlotRoleEnum.COORDINATOR),
        mapped_slots[0],
    )
    if (
        not request.autonomous_coordinator
        and coord_slot.provider != SwarmLaunchSlotProviderEnum.AUTO
    ):
        coordinator_provider = CliEngineEnum(str(coord_slot.provider))
        coordinator_model_id = coord_slot.model_id
        coordinator_effect = coord_slot.effect
    else:
        coordinator_provider = CliEngineEnum(request.provider)
        coordinator_model_id = request.model_id
        coordinator_effect = request.effect

    required: list[str] = [str(request.provider)]
    if str(coordinator_provider) not in required:
        required.append(str(coordinator_provider))
    if not request.autonomous_coordinator:
        for slot in mapped_slots:
            slot_provider = str(slot.provider)
            if (
                slot_provider != SwarmLaunchSlotProviderEnum.AUTO.value
                and slot_provider not in required
            ):
                required.append(slot_provider)
    return _ResolvedRosterPlan(
        effective_count=effective_count,
        coordinator_provider=coordinator_provider,
        coordinator_model_id=coordinator_model_id,
        coordinator_effect=coordinator_effect,
        launch_slots=mapped_slots,
        required_providers=tuple(required),
    )


async def _verify_cli_providers_ready(
    *,
    session: AsyncSession,
    runner_calling: RunnerCalling,
    orchestration_calling: OrchestrationCalling,
    cache_store: RedisCacheStore,
    required_providers: tuple[str, ...],
) -> None:
    """Verify via ConsoleCliApplication that every required CLI provider is runnable and logged in.

    Args:
        session: Request-scoped Console database session.
        runner_calling: Pooled heterarchy-runner caller.
        orchestration_calling: Request-scoped Orchestration caller.
        cache_store: Shared Redis cache store.
        required_providers: Deduplicated CLI provider names required for launch.
    Return:
        None when all required CLI providers are ready.
    """
    settings = await ConsoleCliApplication(
        session=session,
        runner_calling=runner_calling,
        orchestration_calling=orchestration_calling,
        cache_store=cache_store,
    ).read_settings()
    by_tool = {tool.tool: tool for tool in settings.tools}
    for provider in required_providers:
        tool_status = by_tool.get(provider)
        if (
            tool_status is None
            or not tool_status.executable_valid
            or tool_status.login_state == CliLoginStateEnum.LOGGED_OUT.value
        ):
            raise BaseExcept(
                status_code=status.HTTP_409_CONFLICT,
                code="CLI_PROVIDER_NOT_READY",
                message=f"CLI provider '{provider}' is not executable or logged out.",
                retryable=False,
            )


def _resolve_execution_style(*, request: ConsoleLaunchSwarmRequest) -> SwarmExecutionStyleEnum:
    """Resolve the Orchestration execution style from request flags.

    Args:
        request: Validated Console Swarm launch request.
    Return:
        Canonical SwarmExecutionStyleEnum value.
    """
    if request.staged_dag_waves:
        return SwarmExecutionStyleEnum.STAGED_DAG_WAVES
    if request.autonomous_coordinator:
        return SwarmExecutionStyleEnum.AUTONOMOUS
    return SwarmExecutionStyleEnum.MANUAL_ROSTER


def _resolve_worktree_path(*, request: ConsoleLaunchSwarmRequest) -> str:
    """Resolve the default worktree path forwarded to Orchestration launch.

    Args:
        request: Validated Console Swarm launch request.
    Return:
        Non-empty worktree path string.
    """
    host = request.workspace_host_path.strip() if request.workspace_host_path is not None else ""
    if host:
        return host
    relative = request.scope.locator.relative_root.strip()
    return relative or "."


def _clean_optional_string_list(*, values: list[str] | None) -> list[str] | None:
    """Trim string list entries and drop blanks, returning None when empty.

    Args:
        values: Optional list of client-supplied strings.
    Return:
        Non-empty list of trimmed strings or None.
    """
    if values is None:
        return None
    cleaned = [item.strip() for item in values if item.strip()]
    return cleaned if cleaned else None


def _build_orchestration_launch_request(
    *,
    request: ConsoleLaunchSwarmRequest,
    mode: SwarmRunModeRequestSchema,
    roster: _ResolvedRosterPlan,
    query_scope: WorkspaceQueryScopeSchema,
    forge_session_id: UUID | None,
    participant_id: UUID,
) -> LaunchAutonomousSwarmRequest:
    """Assemble the strict Orchestration launch command without mutating prompt or models.

    Args:
        request: Validated Console Swarm launch request.
        mode: Resolved standalone or DAG hybrid run mode.
        roster: Mapped slots and coordinator configuration.
        query_scope: Verified active WorkspaceQueryScopeSchema.
        forge_session_id: Verified pinned Forge session UUID, or None.
        participant_id: Explicit or deterministic Workspace participant UUID.
    Return:
        Strict LaunchAutonomousSwarmRequest ready for SwarmDriverApplication.
    """
    cleaned_title = (request.title.strip() if request.title is not None else "") or None
    cleaned_prior = (
        request.prior_wave_context.strip() if request.prior_wave_context is not None else ""
    ) or None
    return LaunchAutonomousSwarmRequest(
        requestId=request.request_id,
        title=cleaned_title,
        prompt=request.prompt,
        mode=mode,
        executionStyle=_resolve_execution_style(request=request),
        count=roster.effective_count,
        coordinatorProvider=roster.coordinator_provider,
        coordinatorModelId=roster.coordinator_model_id,
        coordinatorEffect=roster.coordinator_effect,
        agentSlots=roster.launch_slots,
        excludedModels=_clean_optional_string_list(values=request.excluded_model_ids),
        approvalMode=request.approval_mode,
        permissions=_resolve_console_permissions(approval_mode=request.approval_mode),
        defaultWorktreePath=_resolve_worktree_path(request=request),
        scope=query_scope,
        forgeSessionId=forge_session_id,
        participantId=participant_id,
        startFromWaveIndex=request.start_from_wave_index,
        priorWaveContext=cleaned_prior,
        reusedRosterNames=_clean_optional_string_list(values=request.reused_roster_names),
    )


class ConsoleSwarmLaunchApplication:
    """BFF orchestrator executing server-side preflight before launching an autonomous Swarm."""

    def __init__(
        self,
        *,
        forge_calling: ForgeCalling,
        orchestration_calling: OrchestrationCalling,
        runner_calling: RunnerCalling,
        session: AsyncSession,
        cache_store: RedisCacheStore,
    ) -> None:
        """Bind request-scoped callers, Console DB session, and Redis cache store.

        Args:
            forge_calling: Request-scoped Forge caller.
            orchestration_calling: Request-scoped Orchestration caller.
            runner_calling: Pooled heterarchy-runner caller.
            session: Request-scoped Console database session.
            cache_store: Shared Redis cache store for CLI settings.
        Return:
            None.
        """
        self._forge_calling = forge_calling
        self._orchestration_calling = orchestration_calling
        self._runner_calling = runner_calling
        self._session = session
        self._cache_store = cache_store

    async def launch_swarm(
        self,
        *,
        workspace_id: UUID,
        request: ConsoleLaunchSwarmRequest,
    ) -> ConsoleLaunchSwarmResponse:
        """Run scope, lease, DAG, and CLI preflight and launch/replay the Swarm in Orchestration.

        Args:
            workspace_id: Target Workspace UUID from the HTTP path.
            request: Validated Console Swarm launch request.
        Return:
            ConsoleLaunchSwarmResponse carrying the launched run, roster, replay flag, and scope.
        """
        query_scope, forge_session_id, participant_id = await _verify_scope_and_lease(
            forge_calling=self._forge_calling,
            orchestration_calling=self._orchestration_calling,
            workspace_id=workspace_id,
            request=request,
            now_ms=now_epoch_ms(),
        )
        mode = await _resolve_launch_mode(
            forge_calling=self._forge_calling,
            scope=request.scope,
            request_id=request.request_id,
            dag_target=request.dag_target,
            explicit_mode=request.mode,
        )
        roster = _resolve_roster_plan(request=request)
        await _verify_cli_providers_ready(
            session=self._session,
            runner_calling=self._runner_calling,
            orchestration_calling=self._orchestration_calling,
            cache_store=self._cache_store,
            required_providers=roster.required_providers,
        )
        launch_request = _build_orchestration_launch_request(
            request=request,
            mode=mode,
            roster=roster,
            query_scope=query_scope,
            forge_session_id=forge_session_id,
            participant_id=participant_id,
        )
        outcome = await SwarmDriverApplication(
            calling=self._orchestration_calling
        ).launch_swarm_run(
            workspace_id=workspace_id,
            request=launch_request,
        )
        if outcome.body_kind is UpstreamReplyKind.ERROR:
            backend_error = OrchestrationBackendErrorResponse.model_validate(outcome.response)
            raise BaseExcept(
                status_code=outcome.status_code,
                code=backend_error.code,
                message=backend_error.message,
                retryable=backend_error.retryable,
            )
        launched = LaunchAutonomousSwarmResponse.model_validate(outcome.response)
        result = ConsoleLaunchSwarmResponse(
            run=launched.run,
            mainChannel=launched.main_channel,
            members=launched.members,
            driverStatus=launched.driver_status,
            replayed=launched.replayed,
            registeredScope=query_scope,
        )
        return result
