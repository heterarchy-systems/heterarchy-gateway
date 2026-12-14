"""S5 idempotent 1-click Doctor playbook orchestrator and Alexandria/CodeGraph diagnostics."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import find_console_project_host_path
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.application.system_health.console_auxiliary_probes_app import (
    AlexandriaReadinessDetail,
    probe_aux_alexandria_with_detail,
    probe_aux_codegraph,
)
from app.console.application.system_health.console_doctor_scope_playbook_app import (
    bound_doctor_text,
    derive_doctor_receipt_id,
    doctor_status_from_health,
    run_reconcile_notifications,
    run_verify_workspace_scope,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.system_health.console_system_health_schema import (
    ConsoleDoctorActionRequest,
    ConsoleDoctorReceiptResponse,
    ConsoleDoctorStepResult,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_system_health_enums import (
    DoctorActionKindEnum,
    DoctorReceiptStatusEnum,
    SubsystemDiagnosticReasonEnum,
    SubsystemHealthStateEnum,
    SubsystemIdEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool


def _build_alexandria_steps(
    *,
    detail: AlexandriaReadinessDetail | None,
    fallback_status: SubsystemHealthStateEnum,
    fallback_reason: SubsystemDiagnosticReasonEnum,
    fallback_summary: str,
) -> tuple[list[ConsoleDoctorStepResult], list[str]]:
    """Convert Alexandria operational readiness detail into Doctor steps and follow-up commands.

    Args:
        detail: Parsed AlexandriaReadinessDetail or None when unreachable.
        fallback_status: Observed aux_alexandria SubsystemHealthStateEnum.
        fallback_reason: Observed aux_alexandria reason code.
        fallback_summary: Observed summary string.
    Return:
        Tuple ``(steps, recommended_commands)``.
    """
    if detail is None:
        return (
            [
                ConsoleDoctorStepResult(
                    name="alexandria_readiness_probe",
                    status=doctor_status_from_health(state=fallback_status),
                    reasonCode=fallback_reason,
                    detail=bound_doctor_text(text=fallback_summary),
                )
            ],
            ["heterarchy-alexandria ops readiness"],
        )
    steps: list[ConsoleDoctorStepResult] = [
        ConsoleDoctorStepResult(
            name="alexandria_database",
            status=(
                DoctorReceiptStatusEnum.SUCCEEDED
                if detail.database_reachable
                else DoctorReceiptStatusEnum.FAILED
            ),
            reasonCode=(
                SubsystemDiagnosticReasonEnum.OK
                if detail.database_reachable
                else SubsystemDiagnosticReasonEnum.REINDEX_REQUIRED
            ),
            detail=f"database.reachable={detail.database_reachable}",
        ),
        ConsoleDoctorStepResult(
            name="alexandria_vault",
            status=(
                DoctorReceiptStatusEnum.SUCCEEDED
                if detail.vault_ready
                else DoctorReceiptStatusEnum.DEGRADED
            ),
            reasonCode=(
                SubsystemDiagnosticReasonEnum.OK
                if detail.vault_ready
                else SubsystemDiagnosticReasonEnum.REINDEX_REQUIRED
            ),
            detail=f"vault.ready={detail.vault_ready}",
        ),
        ConsoleDoctorStepResult(
            name="alexandria_rag",
            status=doctor_status_from_health(state=fallback_status),
            reasonCode=fallback_reason,
            detail=bound_doctor_text(
                text=(
                    f"strategy={detail.effective_strategy}, fts={detail.fts_status}, "
                    f"embedding={detail.embedding_status}, vector={detail.vector_status}"
                )
            ),
        ),
    ]
    commands = (
        ["heterarchy-alexandria ops readiness"]
        if fallback_status != SubsystemHealthStateEnum.HEALTHY
        else []
    )
    return (steps, commands)


async def _run_probe_alexandria_readiness(
    *,
    receipt_id: str,
    alexandria_calling: AlexandriaCalling,
) -> ConsoleDoctorReceiptResponse:
    """Execute the read-only idempotent Alexandria operational readiness diagnostic probe.

    Args:
        receipt_id: Derived execution receipt identifier.
        alexandria_calling: Pooled Alexandria HTTP API caller.
    Return:
        Structured ConsoleDoctorReceiptResponse detailing DB, Vault, and RAG health.
    """
    entry, detail = await probe_aux_alexandria_with_detail(alexandria_calling=alexandria_calling)
    observed = SubsystemHealthStateEnum(entry.status)
    reason = SubsystemDiagnosticReasonEnum(entry.reason_code)
    steps, commands = _build_alexandria_steps(
        detail=detail,
        fallback_status=observed,
        fallback_reason=reason,
        fallback_summary=entry.summary,
    )
    return ConsoleDoctorReceiptResponse(
        receiptId=receipt_id,
        action=DoctorActionKindEnum.PROBE_ALEXANDRIA_READINESS,
        idempotent=True,
        status=doctor_status_from_health(state=observed),
        subsystem=SubsystemIdEnum.AUX_ALEXANDRIA,
        beforeStatus=observed,
        afterStatus=observed,
        summary=bound_doctor_text(text=entry.summary),
        executedAtMs=now_epoch_ms(),
        steps=steps,
        recommendedCommands=commands,
    )


async def _run_probe_codegraph_readiness(
    *,
    receipt_id: str,
    project_id: str | None,
    session: AsyncSession,
) -> ConsoleDoctorReceiptResponse:
    """Execute the idempotent CodeGraph binary and repository index readiness diagnostic probe.

    Args:
        receipt_id: Derived execution receipt identifier.
        project_id: Optional Console project ID locating the local repository path.
        session: Request-scoped Console database session.
    Return:
        Structured ConsoleDoctorReceiptResponse with exact init/sync commands if impaired.
    """
    project_path = (
        await find_console_project_host_path(session=session, project_id=project_id)
        if project_id is not None and project_id.strip()
        else None
    )
    entry = await probe_aux_codegraph(project_host_path=project_path)
    observed = SubsystemHealthStateEnum(entry.status)
    reason = SubsystemDiagnosticReasonEnum(entry.reason_code)
    commands: list[str] = []
    if reason == SubsystemDiagnosticReasonEnum.REINDEX_REQUIRED and project_path is not None:
        commands.append(f"codegraph init {project_path}")
    steps = [
        ConsoleDoctorStepResult(
            name="codegraph_index_probe",
            status=doctor_status_from_health(state=observed),
            reasonCode=reason,
            detail=bound_doctor_text(text=entry.summary),
        )
    ]
    return ConsoleDoctorReceiptResponse(
        receiptId=receipt_id,
        action=DoctorActionKindEnum.PROBE_CODEGRAPH_READINESS,
        idempotent=True,
        status=doctor_status_from_health(state=observed),
        subsystem=SubsystemIdEnum.AUX_CODEGRAPH,
        beforeStatus=observed,
        afterStatus=observed,
        summary=bound_doctor_text(text=entry.summary),
        executedAtMs=now_epoch_ms(),
        steps=steps,
        recommendedCommands=commands,
    )


async def _dispatch_doctor_action(
    *,
    action: DoctorActionKindEnum,
    receipt_id: str,
    project_id: str | None,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    session: AsyncSession,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    alexandria_calling: AlexandriaCalling,
    reconciler: ConsoleNotificationReconciler,
    redis_url: str,
    redis_pool: RedisConnectionPool,
    recipient_id: str,
    authorization: str | None,
) -> ConsoleDoctorReceiptResponse:
    """Dispatch one validated Doctor action to its dedicated idempotent handler.

    Args:
        action: Validated DoctorActionKindEnum value.
        receipt_id: Deterministic or generated receipt ID.
        project_id: Optional Console project ID.
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped project lock registry.
        session: Request-scoped Console DB session.
        forge_calling: Request-scoped Forge caller.
        orchestration_calling: Request-scoped Orchestration caller.
        alexandria_calling: Pooled Alexandria caller.
        reconciler: Application-scoped notification reconciler.
        redis_url: Configured Redis TCP endpoint URL.
        redis_pool: Shared Redis connection pool.
        recipient_id: Local OS account recipient identifier.
        authorization: Optional forwarded Orchestration bearer token.
    Return:
        Structured ConsoleDoctorReceiptResponse.
    """
    if action == DoctorActionKindEnum.VERIFY_WORKSPACE_SCOPE:
        return await run_verify_workspace_scope(
            receipt_id=receipt_id,
            project_id=project_id,
            database=database,
            lock_registry=lock_registry,
            session=session,
            forge_calling=forge_calling,
            orchestration_calling=orchestration_calling,
        )
    if action == DoctorActionKindEnum.RECONCILE_NOTIFICATIONS:
        return await run_reconcile_notifications(
            receipt_id=receipt_id,
            redis_url=redis_url,
            redis_pool=redis_pool,
            reconciler=reconciler,
            recipient_id=recipient_id,
            authorization=authorization,
        )
    if action == DoctorActionKindEnum.PROBE_ALEXANDRIA_READINESS:
        return await _run_probe_alexandria_readiness(
            receipt_id=receipt_id,
            alexandria_calling=alexandria_calling,
        )
    return await _run_probe_codegraph_readiness(
        receipt_id=receipt_id,
        project_id=project_id,
        session=session,
    )


class ConsoleDoctorPlaybookApplication:
    """Idempotent 1-click Doctor playbook runner returning structured execution receipts."""

    def __init__(
        self,
        *,
        database: ConsoleDatabase,
        lock_registry: KeyedProjectLockRegistry,
        session: AsyncSession,
        forge_calling: ForgeCalling,
        orchestration_calling: OrchestrationCalling,
        alexandria_calling: AlexandriaCalling,
        reconciler: ConsoleNotificationReconciler,
        redis_url: str,
        redis_pool: RedisConnectionPool,
    ) -> None:
        """Bind Console storage, lock registry, callers, and notification reconciler.

        Args:
            database: Application-scoped ConsoleDatabase owner.
            lock_registry: Application-scoped project lock registry.
            session: Request-scoped Console database session.
            forge_calling: Request-scoped Forge caller.
            orchestration_calling: Request-scoped Orchestration caller.
            alexandria_calling: Pooled Alexandria API caller.
            reconciler: Application-scoped notification reconciler.
            redis_url: Configured Redis TCP endpoint URL.
            redis_pool: Shared Redis connection pool.
        Return:
            None.
        """
        self._database = database
        self._lock_registry = lock_registry
        self._session = session
        self._forge_calling = forge_calling
        self._orchestration_calling = orchestration_calling
        self._alexandria_calling = alexandria_calling
        self._reconciler = reconciler
        self._redis_url = redis_url
        self._redis_pool = redis_pool

    async def execute_action(
        self,
        *,
        request: ConsoleDoctorActionRequest,
        recipient_id: str,
        authorization: str | None,
    ) -> ConsoleDoctorReceiptResponse:
        """Run one requested idempotent Doctor playbook and return a structured receipt.

        Args:
            request: Validated ConsoleDoctorActionRequest naming the playbook and optional scope.
            recipient_id: Local OS account recipient identifier for notification reconciliation.
            authorization: Optional explicit Orchestration bearer header from the request.
        Return:
            ConsoleDoctorReceiptResponse capturing before/after status, steps, and commands.
        """
        action = DoctorActionKindEnum(request.action)
        receipt_id = derive_doctor_receipt_id(action=action, request_id=request.request_id)
        result = await _dispatch_doctor_action(
            action=action,
            receipt_id=receipt_id,
            project_id=request.project_id,
            database=self._database,
            lock_registry=self._lock_registry,
            session=self._session,
            forge_calling=self._forge_calling,
            orchestration_calling=self._orchestration_calling,
            alexandria_calling=self._alexandria_calling,
            reconciler=self._reconciler,
            redis_url=self._redis_url,
            redis_pool=self._redis_pool,
            recipient_id=recipient_id,
            authorization=authorization,
        )
        return result
