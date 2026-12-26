"""S5 Core authority probes and concurrent Core-vs-Auxiliary health aggregation."""

from __future__ import annotations

import asyncio
from time import perf_counter

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import find_console_project_host_path
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.application.system_health.console_auxiliary_probes_app import (
    build_subsystem_health_entry,
    classify_transport_reason,
    elapsed_probe_ms,
    probe_aux_alexandria_with_detail,
    probe_aux_codegraph,
    probe_aux_notifications,
    probe_aux_runner,
    probe_timeout_seconds,
)
from app.console.schema.system_health.console_system_health_schema import (
    ConsoleSystemHealthResponse,
    SubsystemHealthEntry,
)
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept, ForgeExcept, OrchestrationExcept
from app.shared.ingredient_element.gateway.console_system_health_enums import (
    DoctorActionKindEnum,
    SubsystemDiagnosticReasonEnum,
    SubsystemHealthStateEnum,
    SubsystemIdEnum,
    SubsystemTierEnum,
    SystemHealthBudgetEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool

_ALL_DOCTOR_ACTIONS: tuple[DoctorActionKindEnum, ...] = (
    DoctorActionKindEnum.VERIFY_WORKSPACE_SCOPE,
    DoctorActionKindEnum.RECONCILE_NOTIFICATIONS,
    DoctorActionKindEnum.PROBE_ALEXANDRIA_READINESS,
    DoctorActionKindEnum.PROBE_CODEGRAPH_READINESS,
)


async def probe_core_forge(*, forge_calling: ForgeCalling) -> SubsystemHealthEntry:
    """Probe Forge control-worker readiness on origin ``GET /readyz`` in isolation.

    Args:
        forge_calling: Request-scoped Forge caller.
    Return:
        SubsystemHealthEntry classifying core_forge as HEALTHY, DEGRADED, or OFFLINE.
    """
    started = perf_counter()
    try:
        exchange = await forge_calling.probe_readiness(
            timeout_seconds=probe_timeout_seconds(),
            max_response_bytes=int(SystemHealthBudgetEnum.PROBE_MAX_RESPONSE_BYTES),
        )
    except (ForgeExcept, BaseExcept) as error:
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.CORE_FORGE,
            tier=SubsystemTierEnum.CORE,
            state=SubsystemHealthStateEnum.OFFLINE,
            reason_code=classify_transport_reason(error=error),
            summary=f"Forge readiness probe failed ({error.code}).",
            impact="코어 저장소(Forge) 오프라인 — 쓰기 및 런 실행 차단됨",
            latency_ms=elapsed_probe_ms(started=started),
            recommended_action=DoctorActionKindEnum.VERIFY_WORKSPACE_SCOPE,
        )
    latency = elapsed_probe_ms(started=started)
    payload = as_json_object(value=exchange.payload)
    checks_obj = as_json_object(value=payload.get("checks")) if payload is not None else None
    rust_ci_obj = (
        as_json_object(value=checks_obj.get("rust_ci")) if checks_obj is not None else None
    )
    rust_ci_enabled = (
        rust_ci_obj.get("enabled")
        if rust_ci_obj is not None and isinstance(rust_ci_obj.get("enabled"), bool)
        else None
    )
    is_ready = (
        exchange.status_code == status.HTTP_200_OK
        and payload is not None
        and payload.get("ready") is True
    )
    if is_ready:
        rust_ci_note = (
            f" (rust_ci={'enabled' if rust_ci_enabled else 'disabled'})"
            if rust_ci_enabled is not None
            else ""
        )
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.CORE_FORGE,
            tier=SubsystemTierEnum.CORE,
            state=SubsystemHealthStateEnum.HEALTHY,
            reason_code=SubsystemDiagnosticReasonEnum.OK,
            summary=f"Forge control worker is ready{rust_ci_note}.",
            impact=None,
            latency_ms=latency,
            recommended_action=None,
        )
    return build_subsystem_health_entry(
        subsystem=SubsystemIdEnum.CORE_FORGE,
        tier=SubsystemTierEnum.CORE,
        state=SubsystemHealthStateEnum.DEGRADED,
        reason_code=SubsystemDiagnosticReasonEnum.UPSTREAM_UNHEALTHY,
        summary=f"Forge readiness reported HTTP {exchange.status_code}.",
        impact="코어 저장소(Forge) 준비 미완료 — 쓰기 및 런 실행 지연 가능",
        latency_ms=latency,
        recommended_action=DoctorActionKindEnum.VERIFY_WORKSPACE_SCOPE,
    )


async def probe_core_orchestration(
    *,
    orchestration_calling: OrchestrationCalling,
) -> SubsystemHealthEntry:
    """Probe Orchestration runtime readiness on ``GET /ready`` in isolation.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        SubsystemHealthEntry classifying core_orchestration as HEALTHY, DEGRADED, or OFFLINE.
    """
    started = perf_counter()
    try:
        exchange = await orchestration_calling.probe_readiness(
            timeout_seconds=probe_timeout_seconds(),
            max_response_bytes=int(SystemHealthBudgetEnum.PROBE_MAX_RESPONSE_BYTES),
        )
    except (OrchestrationExcept, BaseExcept) as error:
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.CORE_ORCHESTRATION,
            tier=SubsystemTierEnum.CORE,
            state=SubsystemHealthStateEnum.OFFLINE,
            reason_code=classify_transport_reason(error=error),
            summary=f"Orchestration readiness probe failed ({error.code}).",
            impact="코어 오케스트레이션 오프라인 — DAG 및 토론 실행 불가",
            latency_ms=elapsed_probe_ms(started=started),
            recommended_action=DoctorActionKindEnum.VERIFY_WORKSPACE_SCOPE,
        )
    latency = elapsed_probe_ms(started=started)
    payload = as_json_object(value=exchange.payload)
    ready_status = optional_non_empty_str(value=payload.get("status")) if payload else None
    if exchange.status_code == status.HTTP_200_OK and ready_status == "ready":
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.CORE_ORCHESTRATION,
            tier=SubsystemTierEnum.CORE,
            state=SubsystemHealthStateEnum.HEALTHY,
            reason_code=SubsystemDiagnosticReasonEnum.OK,
            summary="Orchestration backend runtime is ready.",
            impact=None,
            latency_ms=latency,
            recommended_action=None,
        )
    return build_subsystem_health_entry(
        subsystem=SubsystemIdEnum.CORE_ORCHESTRATION,
        tier=SubsystemTierEnum.CORE,
        state=SubsystemHealthStateEnum.DEGRADED,
        reason_code=SubsystemDiagnosticReasonEnum.UPSTREAM_UNHEALTHY,
        summary=f"Orchestration readiness reported HTTP {exchange.status_code}.",
        impact="코어 오케스트레이션 준비 미완료",
        latency_ms=latency,
        recommended_action=DoctorActionKindEnum.VERIFY_WORKSPACE_SCOPE,
    )


def aggregate_system_health(
    *,
    core: list[SubsystemHealthEntry],
    auxiliary: list[SubsystemHealthEntry],
    checked_at_ms: int,
) -> ConsoleSystemHealthResponse:
    """Combine separated core and auxiliary entries enforcing auxiliary degradation isolation.

    Args:
        core: Ordered core authority entries (core_forge, core_orchestration).
        auxiliary: Ordered auxiliary channel entries.
        checked_at_ms: Server probe completion timestamp in Unix milliseconds.
    Return:
        ConsoleSystemHealthResponse where coreOperational depends solely on core authorities.
    """
    core_operational = all(entry.status == SubsystemHealthStateEnum.HEALTHY for entry in core)
    degraded_aux_count = sum(
        1 for entry in auxiliary if entry.status != SubsystemHealthStateEnum.HEALTHY
    )
    if any(entry.status == SubsystemHealthStateEnum.OFFLINE for entry in core):
        overall = SubsystemHealthStateEnum.OFFLINE
    elif not core_operational or degraded_aux_count > 0:
        overall = SubsystemHealthStateEnum.DEGRADED
    else:
        overall = SubsystemHealthStateEnum.HEALTHY
    response = ConsoleSystemHealthResponse(
        overallStatus=overall,
        coreOperational=core_operational,
        degradedAuxiliaryCount=degraded_aux_count,
        checkedAtMs=checked_at_ms,
        core=core,
        auxiliary=auxiliary,
        availableDoctorActions=list(_ALL_DOCTOR_ACTIONS),
    )
    return response


class ConsoleSystemHealthApplication:
    """Concurrent isolated health aggregator for Core and Auxiliary Console subsystems."""

    def __init__(
        self,
        *,
        forge_calling: ForgeCalling,
        orchestration_calling: OrchestrationCalling,
        alexandria_calling: AlexandriaCalling,
        runner_calling: RunnerCalling,
        reconciler: ConsoleNotificationReconciler,
        redis_url: str,
        redis_pool: RedisConnectionPool,
        session: AsyncSession,
    ) -> None:
        """Bind upstream callers, Redis store, notification reconciler, and Console DB session.

        Args:
            forge_calling: Request-scoped Forge caller.
            orchestration_calling: Request-scoped Orchestration caller.
            alexandria_calling: Pooled Alexandria API caller.
            runner_calling: Pooled local heterarchy-runner caller.
            reconciler: Application-scoped notification reconciler.
            redis_url: Configured Redis TCP endpoint URL.
            redis_pool: Shared Redis connection pool.
            session: Request-scoped Console database session.
        Return:
            None.
        """
        self._forge_calling = forge_calling
        self._orchestration_calling = orchestration_calling
        self._alexandria_calling = alexandria_calling
        self._runner_calling = runner_calling
        self._reconciler = reconciler
        self._redis_url = redis_url
        self._redis_pool = redis_pool
        self._session = session

    async def read_system_health(
        self,
        *,
        project_id: str | None = None,
    ) -> ConsoleSystemHealthResponse:
        """Concurrently probe all core and auxiliary subsystems with strict failure isolation.

        Args:
            project_id: Optional Console project identifier for CodeGraph index verification.
        Return:
            ConsoleSystemHealthResponse separating Core authorities from Auxiliary subsystems.
        """
        project_path = (
            await find_console_project_host_path(session=self._session, project_id=project_id)
            if project_id is not None and project_id.strip()
            else None
        )
        async with asyncio.TaskGroup() as group:
            forge_task = group.create_task(probe_core_forge(forge_calling=self._forge_calling))
            orch_task = group.create_task(
                probe_core_orchestration(orchestration_calling=self._orchestration_calling)
            )
            notif_task = group.create_task(
                probe_aux_notifications(
                    redis_url=self._redis_url,
                    redis_pool=self._redis_pool,
                    reconciler=self._reconciler,
                )
            )
            alex_task = group.create_task(
                probe_aux_alexandria_with_detail(alexandria_calling=self._alexandria_calling)
            )
            cg_task = group.create_task(probe_aux_codegraph(project_host_path=project_path))
            runner_task = group.create_task(probe_aux_runner(runner_calling=self._runner_calling))
        alex_entry, _alex_detail = alex_task.result()
        result = aggregate_system_health(
            core=[forge_task.result(), orch_task.result()],
            auxiliary=[
                notif_task.result(),
                alex_entry,
                cg_task.result(),
                runner_task.result(),
            ],
            checked_at_ms=now_epoch_ms(),
        )
        return result
