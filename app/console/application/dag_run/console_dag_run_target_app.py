"""Roster slot mapping and CLI readiness checks for Console DAG runs."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_cli_app import ConsoleCliSettingsApplication
from app.console.schema.dag_run.console_dag_run_schema import (
    ConsoleLaunchAgentSlotSchema,
    ConsoleLaunchDagRunRequest,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchDagRunAgentSlotSchema,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CliLoginStateEnum,
    ScheduleComposerRoleEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunExecutionStyleEnum,
    DagRunLaunchSlotProviderEnum,
    DagRunLaunchSlotRoleEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    ExecutionPlanKindEnum,
    StaffingPolicyKindEnum,
)
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.redis.redis_store import RedisCacheStore

_READ_ONLY_NEW_ROLES: tuple[DagRunLaunchSlotRoleEnum, ...] = (
    DagRunLaunchSlotRoleEnum.RESEARCHER,
    DagRunLaunchSlotRoleEnum.REVIEWER,
    DagRunLaunchSlotRoleEnum.SYNTHESIZER,
)
_READ_ONLY_ROSTER_ROLES: tuple[DagRunLaunchSlotRoleEnum, ...] = (
    DagRunLaunchSlotRoleEnum.COORDINATOR,
    DagRunLaunchSlotRoleEnum.RESEARCHER,
    DagRunLaunchSlotRoleEnum.REVIEWER,
    DagRunLaunchSlotRoleEnum.SYNTHESIZER,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedDagRunRosterPlan:
    """Mapped launch slots, coordinator credentials, and required CLI providers."""

    effective_count: int
    coordinator_provider: CliEngineEnum
    coordinator_model_id: str
    coordinator_effect: str
    launch_slots: list[LaunchDagRunAgentSlotSchema] | None
    required_providers: tuple[str, ...]
    read_only_roster: bool


def deterministic_sub_request_id(*, namespace_label: str, request_id: UUID) -> UUID:
    """Derive a stable UUIDv5 sub-request identifier from the client idempotency key.

    Args:
        namespace_label: Distinct sub-operation prefix.
        request_id: Client-supplied canonical idempotency UUID.
    Return:
        Deterministic UUIDv5 safe for idempotent replays.
    """
    result = uuid5(NAMESPACE_URL, f"{namespace_label}:{request_id}")
    return result


def _map_console_slots(
    *,
    slots: list[ConsoleLaunchAgentSlotSchema],
) -> list[LaunchDagRunAgentSlotSchema]:
    """Map composer agent slots to Orchestration slots without model catalog fallback.

    Args:
        slots: Client-supplied composer agent slots.
    Return:
        Ordered LaunchDagRunAgentSlotSchema list preserving models and writeFiles untouched.
    """
    explicit_coordinator_present = any(
        slot.role == ScheduleComposerRoleEnum.COORDINATOR for slot in slots
    )
    leader_promoted = False
    mapped: list[LaunchDagRunAgentSlotSchema] = []
    for slot in slots:
        if slot.role == ScheduleComposerRoleEnum.LEADER_CANDIDATE:
            if not explicit_coordinator_present and not leader_promoted:
                mapped_role = DagRunLaunchSlotRoleEnum.COORDINATOR
                leader_promoted = True
            else:
                mapped_role = DagRunLaunchSlotRoleEnum.WORKER
        else:
            mapped_role = DagRunLaunchSlotRoleEnum(str(slot.role))
        cleaned_objective = (slot.objective.strip() if slot.objective is not None else "") or None
        cleaned_write_files = (
            [entry.strip() for entry in slot.write_files if entry.strip()]
            if slot.write_files is not None
            else None
        )
        normalized_write_files = cleaned_write_files if cleaned_write_files else None
        if mapped_role in _READ_ONLY_NEW_ROLES and normalized_write_files is not None:
            raise BaseExcept(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="READ_ONLY_ROLE_WRITE_FORBIDDEN",
                message=(f"Role '{mapped_role.value}' is read-only and cannot declare writeFiles."),
                retryable=False,
            )
        effective_allow_subagents = (
            False if mapped_role == DagRunLaunchSlotRoleEnum.SYNTHESIZER else slot.allow_subagents
        )
        mapped.append(
            LaunchDagRunAgentSlotSchema(
                role=mapped_role,
                provider=slot.provider,
                modelId=slot.model_id,
                effect=slot.effect,
                objective=cleaned_objective,
                personaSkillId=slot.persona_skill_id,
                allowSubagents=effective_allow_subagents,
                writeFiles=normalized_write_files,
                seatCriticality=slot.seat_criticality,
            )
        )
    return mapped


def resolve_execution_contract(
    *,
    request: ConsoleLaunchDagRunRequest,
) -> tuple[ExecutionPlanKindEnum, StaffingPolicyKindEnum]:
    """Infer canonical (executionPlan, staffingPolicy) from explicit fields or legacy flags.

    Args:
        request: Validated Console DAG-run launch request.
    Return:
        Canonical ``(ExecutionPlanKindEnum, StaffingPolicyKindEnum)`` pair.
    """
    execution_plan = (
        ExecutionPlanKindEnum(request.execution_plan)
        if request.execution_plan is not None
        else ExecutionPlanKindEnum.GRAPH
    )
    staffing_policy = (
        StaffingPolicyKindEnum(request.staffing_policy)
        if request.staffing_policy is not None
        else (
            StaffingPolicyKindEnum.AUTO
            if request.autonomous_coordinator or not request.agent_slots
            else StaffingPolicyKindEnum.MANUAL
        )
    )
    return (execution_plan, staffing_policy)


def resolve_execution_style(
    *,
    request: ConsoleLaunchDagRunRequest,
    staffing_policy: StaffingPolicyKindEnum,
) -> DagRunExecutionStyleEnum:
    """Resolve the Orchestration execution style from request flags and staffing policy.

    Args:
        request: Validated Console DAG-run launch request.
        staffing_policy: Resolved canonical staffing policy kind.
    Return:
        Canonical DagRunExecutionStyleEnum value.
    """
    if request.staged_dag_waves:
        return DagRunExecutionStyleEnum.STAGED_DAG_WAVES
    if staffing_policy is StaffingPolicyKindEnum.AUTO:
        return DagRunExecutionStyleEnum.AUTONOMOUS
    return DagRunExecutionStyleEnum.MANUAL_ROSTER


def resolve_roster_plan(*, request: ConsoleLaunchDagRunRequest) -> ResolvedDagRunRosterPlan:
    """Compute effective roster size, mapped slots, coordinator spec, and required CLI providers.

    Args:
        request: Validated Console DAG-run launch request.
    Return:
        Immutable ResolvedDagRunRosterPlan without performing model catalog substitution.
    """
    _, staffing_policy = resolve_execution_contract(request=request)
    slots = request.agent_slots
    if not slots:
        return ResolvedDagRunRosterPlan(
            effective_count=request.count,
            coordinator_provider=CliEngineEnum(request.provider),
            coordinator_model_id=request.model_id,
            coordinator_effect=request.effect,
            launch_slots=None,
            required_providers=(str(request.provider),),
            read_only_roster=False,
        )
    is_auto_staffed = staffing_policy is StaffingPolicyKindEnum.AUTO
    mapped_slots = _map_console_slots(slots=slots)
    effective_count = len(mapped_slots) if not is_auto_staffed else request.count
    coord_slot = next(
        (slot for slot in mapped_slots if slot.role == DagRunLaunchSlotRoleEnum.COORDINATOR),
        mapped_slots[0],
    )
    if not is_auto_staffed and coord_slot.provider != DagRunLaunchSlotProviderEnum.AUTO:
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
    if not is_auto_staffed:
        for slot in mapped_slots:
            slot_provider = str(slot.provider)
            if (
                slot_provider != DagRunLaunchSlotProviderEnum.AUTO.value
                and slot_provider not in required
            ):
                required.append(slot_provider)
    read_only_roster = (
        not is_auto_staffed
        and bool(mapped_slots)
        and all(slot.role in _READ_ONLY_ROSTER_ROLES for slot in mapped_slots)
    )
    return ResolvedDagRunRosterPlan(
        effective_count=effective_count,
        coordinator_provider=coordinator_provider,
        coordinator_model_id=coordinator_model_id,
        coordinator_effect=coordinator_effect,
        launch_slots=mapped_slots,
        required_providers=tuple(required),
        read_only_roster=read_only_roster,
    )


async def verify_cli_providers_ready(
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
    settings = await ConsoleCliSettingsApplication(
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


def resolve_console_permissions(
    *,
    approval_mode: ConsoleChatApprovalModeEnum | None,
    ceo_full_delegation: bool,
    has_writable_mcp: bool,
) -> ExecutionPermissionsSchema:
    """Map Console launch approval mode to explicit CLI execution permission flags.

    Args:
        approval_mode: Optional normalized CLI approval mode.
        ceo_full_delegation: True when CEO full delegation authorizes operational MCP writes.
        has_writable_mcp: True when registered write-capable MCP servers are bound to this launch.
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
        allowNetwork=ceo_full_delegation or has_writable_mcp,
    )


def resolve_worktree_path(
    *,
    request: ConsoleLaunchDagRunRequest,
    verified_root_path: str | None,
) -> str:
    """Resolve the default worktree path forwarded to Orchestration launch.

    Args:
        request: Validated Console DAG-run launch request.
        verified_root_path: Authoritative filesystem root decoded from Forge workspace.inventory.
    Return:
        Non-empty worktree path string.
    """
    host = request.workspace_host_path.strip() if request.workspace_host_path is not None else ""
    if host:
        return host
    verified = verified_root_path.strip() if verified_root_path is not None else ""
    if verified:
        return verified
    relative = request.scope.locator.relative_root.strip()
    return relative or "."


def clean_optional_string_list(*, values: list[str] | None) -> list[str] | None:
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
