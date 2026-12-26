"""Console BFF DAG-run launch preflight application orchestrating Forge, Orchestration, and CLI checks."""

from __future__ import annotations

from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_model_catalog_app import ConsoleModelCatalogApplication
from app.console.application.dag_run.console_dag_context_pack_app import (
    assemble_optional_launch_turn_context_pack,
)
from app.console.application.dag_run.console_dag_run_context_app import (
    assert_no_conflicting_forge_lease,
    expected_forge_locator,
    verify_forge_workspace_scope,
    verify_or_register_orchestration_scope,
    verify_pinned_forge_lease,
)
from app.console.application.dag_run.console_dag_run_target_app import (
    ResolvedDagRunRosterPlan,
    clean_optional_string_list,
    deterministic_sub_request_id,
    resolve_console_permissions,
    resolve_execution_contract,
    resolve_execution_style,
    resolve_roster_plan,
    resolve_worktree_path,
    verify_cli_providers_ready,
    verify_console_dag_target,
)
from app.console.application.mcp_registry.console_mcp_dag_launch_app import (
    resolve_workspace_dag_run_mcp_context,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    reconcile_runner_mcp_config_if_needed,
    require_runner_mcp_config_applied,
)
from app.console.application.runtime.console_runtime_settings_app import (
    assert_cli_providers_enabled,
)
from app.console.exceptions.console_exceptions import ConsoleDagRunPreflightError
from app.console.schema.dag_run.console_dag_run_schema import (
    ConsoleLaunchDagRunRequest,
    ConsoleLaunchDagRunResponse,
    ConsoleRegisteredScopeInputSchema,
)
from app.console.utils import cli_utils
from app.console.utils.time_utils import now_epoch_ms
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.orchestration.application.dag_run.dag_run_driver_app import DagRunDriverApplication
from app.orchestration.exceptions.orchestration_exceptions import OrchestrationBackendErrorResponse
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchAutonomousDagRunRequest,
    LaunchAutonomousDagRunResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_mcp_schema import (
    LaunchDagRunMcpServerSchema,
)
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.dag_run_enums import DagRunLaunchSlotProviderEnum
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.utils.model_policy import normalize_model_identity


def _is_console_write_approval_mode(
    *,
    approval_mode: ConsoleChatApprovalModeEnum | None,
) -> bool:
    """Report whether interactive Console DAG-run launch requires write authority.

    Args:
        approval_mode: Optional normalized CLI approval mode.
    Return:
        True for write/default modes, False only for explicit read-only modes.
    """
    result = approval_mode != ConsoleChatApprovalModeEnum.READ_ONLY
    return result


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
    request: ConsoleLaunchDagRunRequest,
    read_only_roster: bool,
    now_ms: int,
) -> tuple[WorkspaceQueryScopeSchema, UUID | None, UUID, str | None]:
    """Execute Steps 1-3: scope path check, Forge/Orchestration scope verification, and lease check.

    Args:
        forge_calling: Request-scoped Forge caller.
        orchestration_calling: Request-scoped Orchestration caller.
        workspace_id: Workspace UUID from the HTTP path.
        request: Validated Console DAG-run launch request.
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Tuple ``(query_scope, forge_session_id, participant_id, verified_root_path)``.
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
        locator, verified_root_path = await verify_forge_workspace_scope(
            forge_calling=forge_calling,
            scope=request.scope,
            location_request_id=deterministic_sub_request_id(
                namespace_label="console-dag-run-location",
                request_id=request.request_id,
            ),
            workspace_request_id=deterministic_sub_request_id(
                namespace_label="console-dag-run-workspace",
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
            register_request_id=deterministic_sub_request_id(
                namespace_label="console-dag-run-scope",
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
                request_id=deterministic_sub_request_id(
                    namespace_label="console-dag-run-lease",
                    request_id=request.request_id,
                ),
            )
            return (
                query_scope,
                pinned.forge_session_id,
                request.authority.participant_id,
                verified_root_path,
            )
        if not read_only_roster and _is_console_write_approval_mode(
            approval_mode=request.approval_mode
        ):
            await assert_no_conflicting_forge_lease(
                forge_calling=forge_calling,
                scope=request.scope,
                locator=locator,
                now_ms=now_ms,
                request_id=deterministic_sub_request_id(
                    namespace_label="console-dag-run-activities",
                    request_id=request.request_id,
                ),
            )
    except ConsoleDagRunPreflightError as error:
        raise BaseExcept(
            status_code=error.status_code,
            code=error.code,
            message=error.message,
            retryable=False,
        ) from error

    participant_id = deterministic_sub_request_id(
        namespace_label="console-dag-run-participant",
        request_id=request.request_id,
    )
    return (query_scope, None, participant_id, verified_root_path)


def _collect_explicit_launch_providers(
    *,
    request: ConsoleLaunchDagRunRequest,
    roster: ResolvedDagRunRosterPlan,
) -> tuple[str, ...]:
    """Collect every explicit CLI provider referenced by a DAG-run launch request or slot.

    Args:
        request: Validated Console DAG-run launch request.
        roster: Resolved roster plan and mapped launch slots.
    Return:
        Deduplicated tuple of explicit CLI provider names (excluding ``auto``).
    """
    providers: list[str] = [str(request.provider), str(roster.coordinator_provider)]
    if roster.launch_slots is not None:
        for slot in roster.launch_slots:
            slot_provider = str(slot.provider)
            if slot_provider != DagRunLaunchSlotProviderEnum.AUTO.value:
                providers.append(slot_provider)
    result = tuple(dict.fromkeys(providers))
    return result


def _collect_explicit_launch_model_ids(
    *,
    request: ConsoleLaunchDagRunRequest,
    roster: ResolvedDagRunRosterPlan,
) -> tuple[str, ...]:
    """Collect every explicit model identifier referenced by coordinator or slot overrides.

    Args:
        request: Validated Console DAG-run launch request.
        roster: Resolved roster plan and mapped launch slots.
    Return:
        Deduplicated tuple of model identifiers requested by the caller.
    """
    models: list[str] = [request.model_id, roster.coordinator_model_id]
    if roster.launch_slots is not None:
        models.extend(slot.model_id for slot in roster.launch_slots)
    result = tuple(dict.fromkeys(models))
    return result


async def _enforce_enabled_cli_and_merge_exclusions(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    request: ConsoleLaunchDagRunRequest,
    roster: ResolvedDagRunRosterPlan,
) -> list[str] | None:
    """Reject disabled CLI selections (422) and union disabled-provider catalog models into exclusions.

    Args:
        session: Request-scoped Console database session.
        orchestration_calling: Request-scoped Orchestration caller for model catalog reads.
        request: Validated Console DAG-run launch request.
        roster: Resolved roster plan and mapped slots.
    Return:
        Deduplicated list of excluded model IDs to forward to Orchestration, or None when empty.
    """
    enabled_map = await assert_cli_providers_enabled(
        session=session,
        providers=_collect_explicit_launch_providers(request=request, roster=roster),
    )
    base_excluded = clean_optional_string_list(values=request.excluded_model_ids) or []
    disabled_providers = tuple(
        tool for tool in cli_utils.CLI_BINARY_NAMES if not enabled_map.get(tool, True)
    )
    if not disabled_providers:
        result = base_excluded if base_excluded else None
        return result
    try:
        catalog = await ConsoleModelCatalogApplication(
            orchestration_calling=orchestration_calling
        ).read_catalog()
    except OrchestrationExcept as error:
        raise BaseExcept(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="MODEL_CATALOG_UNAVAILABLE",
            message=(
                "Model catalog is unavailable while enforcing disabled CLI provider exclusions."
            ),
            retryable=True,
        ) from error
    disabled_model_ids = [
        model.id for model in catalog.models if str(model.provider) in disabled_providers
    ]
    disabled_identities = {
        normalize_model_identity(model=model_id) for model_id in disabled_model_ids
    }
    for explicit_model in _collect_explicit_launch_model_ids(request=request, roster=roster):
        if normalize_model_identity(model=explicit_model) in disabled_identities:
            raise BaseExcept(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="CLI_PROVIDER_DISABLED",
                message=f"Model '{explicit_model}' belongs to a disabled CLI provider.",
                retryable=False,
            )
    merged = list(dict.fromkeys([*base_excluded, *disabled_model_ids]))
    result = merged if merged else None
    return result


def _build_orchestration_launch_request(
    *,
    request: ConsoleLaunchDagRunRequest,
    roster: ResolvedDagRunRosterPlan,
    query_scope: WorkspaceQueryScopeSchema,
    forge_session_id: UUID | None,
    participant_id: UUID,
    verified_root_path: str | None,
    excluded_models: list[str] | None,
    mcp_servers: list[LaunchDagRunMcpServerSchema] | None,
) -> LaunchAutonomousDagRunRequest:
    """Assemble the strict Orchestration launch command without mutating prompt or models.

    Args:
        request: Validated Console DAG-run launch request.
        roster: Mapped slots and coordinator configuration.
        query_scope: Verified active WorkspaceQueryScopeSchema.
        forge_session_id: Verified pinned Forge session UUID, or None.
        participant_id: Explicit or deterministic Workspace participant UUID.
        verified_root_path: Authoritative filesystem root decoded from Forge workspace.inventory.
        excluded_models: Effective excluded model IDs including disabled CLI catalog models.
    Return:
        Strict LaunchAutonomousDagRunRequest ready for DagRunDriverApplication.
    """
    _, staffing_policy = resolve_execution_contract(request=request)
    cleaned_title = (request.title.strip() if request.title is not None else "") or None
    cleaned_prior = (
        request.prior_wave_context.strip() if request.prior_wave_context is not None else ""
    ) or None
    effective_approval_mode = (
        ConsoleChatApprovalModeEnum.READ_ONLY if roster.read_only_roster else request.approval_mode
    )
    has_writable_mcp = any(
        str(server.access_class) == "write_capable" for server in (mcp_servers or ())
    )
    return LaunchAutonomousDagRunRequest(
        requestId=request.request_id,
        title=cleaned_title,
        prompt=request.prompt,
        executionStyle=resolve_execution_style(
            request=request,
            staffing_policy=staffing_policy,
        ),
        executionPlan=request.execution_plan,
        staffingPolicy=request.staffing_policy,
        count=roster.effective_count,
        coordinatorProvider=roster.coordinator_provider,
        coordinatorModelId=roster.coordinator_model_id,
        coordinatorEffect=roster.coordinator_effect,
        agentSlots=roster.launch_slots,
        excludedModels=excluded_models,
        approvalMode=effective_approval_mode,
        permissions=resolve_console_permissions(
            approval_mode=effective_approval_mode,
            ceo_full_delegation=bool(request.ceo_full_delegation),
            has_writable_mcp=has_writable_mcp,
        ),
        defaultWorktreePath=resolve_worktree_path(
            request=request,
            verified_root_path=verified_root_path,
        ),
        scope=query_scope,
        scopedSource=None,
        forgeSessionId=forge_session_id,
        participantId=participant_id,
        startFromWaveIndex=request.start_from_wave_index,
        priorWaveContext=cleaned_prior,
        reusedRosterNames=clean_optional_string_list(values=request.reused_roster_names),
        teamId=request.team_id,
        organizationId=request.organization_id,
        acceptanceCriteria=request.acceptance_criteria or None,
        captureBaseline=request.capture_baseline,
        taskLane=request.task_lane,
        mcpServers=mcp_servers,
        settlementMode=request.settlement_mode,
        ceoFullDelegation=request.ceo_full_delegation,
        allowDegradedCeoSettlement=request.allow_degraded_ceo_settlement,
    )


async def _resolve_console_launch_mcp_servers(
    *,
    session: AsyncSession,
    workspace_id: UUID,
    request: ConsoleLaunchDagRunRequest,
    runner_calling: RunnerCalling,
) -> list[LaunchDagRunMcpServerSchema] | None:
    """Resolve effective MCP servers for Console DAG-run launch and sync Runner best-effort.

    Args:
        session: Open async console database session.
        workspace_id: Target workspace UUID.
        request: Validated Console DAG-run launch request.
        runner_calling: Pooled heterarchy-runner caller.
    Return:
        Non-empty LaunchDagRunMcpServerSchema list or None when omitted/empty.
    """
    if request.mcp_servers is not None:
        return request.mcp_servers
    mcp_context = await resolve_workspace_dag_run_mcp_context(
        session=session,
        workspace_id=workspace_id,
    )
    sync_status = await reconcile_runner_mcp_config_if_needed(
        runner_calling=runner_calling,
        runner_sync_body=mcp_context.runner_sync_body,
    )
    require_runner_mcp_config_applied(sync_status=sync_status)
    return mcp_context.mcp_servers


class ConsoleDagRunLaunchApplication:
    """BFF orchestrator executing server-side preflight before launching an autonomous DAG run."""

    def __init__(
        self,
        *,
        forge_calling: ForgeCalling,
        orchestration_calling: OrchestrationCalling,
        runner_calling: RunnerCalling,
        session: AsyncSession,
        cache_store: RedisCacheStore,
        alexandria_calling: AlexandriaCalling,
    ) -> None:
        """Bind request-scoped callers, Console DB session, and Redis cache store.

        Args:
            forge_calling: Request-scoped Forge caller.
            orchestration_calling: Request-scoped Orchestration caller.
            runner_calling: Pooled heterarchy-runner caller.
            session: Request-scoped Console database session.
            cache_store: Shared Redis cache store for CLI settings.
            alexandria_calling: Pooled Alexandria caller for G3 context packs.
        Return:
            None.
        """
        self._forge_calling = forge_calling
        self._orchestration_calling = orchestration_calling
        self._runner_calling = runner_calling
        self._session = session
        self._cache_store = cache_store
        self._alexandria_calling = alexandria_calling

    async def launch_dag_run(
        self,
        *,
        workspace_id: UUID,
        request: ConsoleLaunchDagRunRequest,
    ) -> tuple[int, ConsoleLaunchDagRunResponse]:
        """Run scope, lease, DAG, and CLI preflight and launch/replay the DAG run in Orchestration.

        Args:
            workspace_id: Target Workspace UUID from the HTTP path.
            request: Validated Console DAG-run launch request.
        Return:
            Tuple of ``(status_code, ConsoleLaunchDagRunResponse)``.
        """
        roster = resolve_roster_plan(request=request)
        (
            query_scope,
            forge_session_id,
            participant_id,
            verified_root_path,
        ) = await _verify_scope_and_lease(
            forge_calling=self._forge_calling,
            orchestration_calling=self._orchestration_calling,
            workspace_id=workspace_id,
            request=request,
            read_only_roster=roster.read_only_roster,
            now_ms=now_epoch_ms(),
        )
        await verify_console_dag_target(
            forge_calling=self._forge_calling,
            scope=request.scope,
            request_id=request.request_id,
            dag_target=request.dag_target,
        )
        effective_excluded_models = await _enforce_enabled_cli_and_merge_exclusions(
            session=self._session,
            orchestration_calling=self._orchestration_calling,
            request=request,
            roster=roster,
        )
        await verify_cli_providers_ready(
            session=self._session,
            runner_calling=self._runner_calling,
            orchestration_calling=self._orchestration_calling,
            cache_store=self._cache_store,
            required_providers=roster.required_providers,
        )
        effective_mcp_servers = await _resolve_console_launch_mcp_servers(
            session=self._session,
            workspace_id=workspace_id,
            request=request,
            runner_calling=self._runner_calling,
        )
        launch_request = _build_orchestration_launch_request(
            request=request,
            roster=roster,
            query_scope=query_scope,
            forge_session_id=forge_session_id,
            participant_id=participant_id,
            verified_root_path=verified_root_path,
            excluded_models=effective_excluded_models,
            mcp_servers=effective_mcp_servers,
        )
        outcome = await DagRunDriverApplication(
            calling=self._orchestration_calling
        ).submit_prepared_dag_run(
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
        turn_context_pack = await assemble_optional_launch_turn_context_pack(
            workspace_id=workspace_id,
            request=request,
            verified_root_path=verified_root_path,
            alexandria_calling=self._alexandria_calling,
        )
        launched = LaunchAutonomousDagRunResponse.model_validate(outcome.response)
        response = ConsoleLaunchDagRunResponse(
            run=launched.run,
            members=launched.members,
            driverStatus=launched.driver_status,
            replayed=launched.replayed,
            registeredScope=query_scope,
            turnContextPack=turn_context_pack,
        )
        result = (outcome.status_code, response)
        return result
