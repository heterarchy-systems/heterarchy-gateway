"""Idempotent S5 Doctor playbooks for workspace scope verification and notification reconciliation."""

from __future__ import annotations

from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import load_console_projects
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_project_scope_app import ConsoleProjectScopeApplication
from app.console.application.hub.console_project_scope_intent_store import list_scope_intent_records
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.application.system_health.console_auxiliary_probes_app import (
    classify_transport_reason,
    probe_aux_notifications,
)
from app.console.application.system_health.console_subsystem_probes_app import probe_core_forge
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.hub.console_project_scope_intent_schema import ScopeProvisionIntentsFilter
from app.console.schema.system_health.console_system_health_schema import (
    ConsoleDoctorReceiptResponse,
    ConsoleDoctorStepResult,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.forge.forge_enums import ForgeErrorCodeEnum
from app.shared.ingredient_element.gateway.console_hub_enums import ScopeProvisionIntentStatusEnum
from app.shared.ingredient_element.gateway.console_system_health_enums import (
    DoctorActionKindEnum,
    DoctorReceiptStatusEnum,
    SubsystemDiagnosticReasonEnum,
    SubsystemHealthStateEnum,
    SubsystemIdEnum,
    SystemHealthBudgetEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool


def derive_doctor_receipt_id(*, action: DoctorActionKindEnum, request_id: str | None) -> str:
    """Build a deterministic receipt ID when requestId is supplied, else a fresh UUID receipt.

    Args:
        action: Executed Doctor playbook action.
        request_id: Optional caller idempotency key.
    Return:
        Bounded non-empty receipt identifier string.
    """
    cleaned = request_id.strip() if request_id is not None and request_id.strip() else None
    if cleaned is not None:
        stable_uuid = uuid5(NAMESPACE_URL, f"console-doctor:{action.value}:{cleaned}")
        return f"doctor-{action.value}-{stable_uuid.hex[:16]}"
    return f"doctor-{action.value}-{uuid4().hex[:16]}"


def bound_doctor_text(*, text: str) -> str:
    """Bound receipt summary and step detail strings to SystemHealthBudgetEnum.MAX_DETAIL_CHARS.

    Args:
        text: Unbounded human-readable diagnostic string.
    Return:
        Non-empty string capped to MAX_DETAIL_CHARS.
    """
    cleaned = text.strip() or "ok"
    return cleaned[: int(SystemHealthBudgetEnum.MAX_DETAIL_CHARS)]


def doctor_status_from_health(*, state: SubsystemHealthStateEnum) -> DoctorReceiptStatusEnum:
    """Map observed subsystem tri-state health into a Doctor receipt status.

    Args:
        state: SubsystemHealthStateEnum observed after playbook execution.
    Return:
        SUCCEEDED for HEALTHY, DEGRADED for DEGRADED, FAILED for OFFLINE.
    """
    if state == SubsystemHealthStateEnum.HEALTHY:
        return DoctorReceiptStatusEnum.SUCCEEDED
    if state == SubsystemHealthStateEnum.DEGRADED:
        return DoctorReceiptStatusEnum.DEGRADED
    return DoctorReceiptStatusEnum.FAILED


_TRANSPORT_FAILURE_STATUSES: tuple[int, ...] = (
    status.HTTP_502_BAD_GATEWAY,
    status.HTTP_503_SERVICE_UNAVAILABLE,
    status.HTTP_504_GATEWAY_TIMEOUT,
)


def _classify_ensure_scope_error(
    *,
    error: BaseExcept,
) -> tuple[SubsystemDiagnosticReasonEnum, bool]:
    """Distinguish upstream outages from scope/contract failures during ensure_scope.

    Args:
        error: BaseExcept raised while executing ConsoleProjectScopeApplication.ensure_scope.
    Return:
        Tuple ``(reason_code, is_transport_offline)``.
    """
    if (
        error.code == ForgeErrorCodeEnum.FORGE_UNAVAILABLE  # Forge sends it with HTTP 409.
        or error.status_code in _TRANSPORT_FAILURE_STATUSES
        or "timeout" in error.code
        or "transport" in error.code
    ):
        return (classify_transport_reason(error=error), True)
    return (SubsystemDiagnosticReasonEnum.SCOPE_MISSING, False)


async def run_verify_workspace_scope(
    *,
    receipt_id: str,
    project_id: str | None,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    session: AsyncSession,
    forge_calling: ForgeCalling,
) -> ConsoleDoctorReceiptResponse:
    """Verify persisted workspace scopes and optionally re-confirm one project via ensure-scope.

    Args:
        receipt_id: Derived execution receipt identifier.
        project_id: Optional Console project ID to re-verify via idempotent ensure_scope.
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped project lock registry.
        session: Request-scoped Console database session.
        forge_calling: Request-scoped Forge caller.
    Return:
        Structured ConsoleDoctorReceiptResponse summarizing scope and Forge health.
    """
    forge_entry = await probe_core_forge(forge_calling=forge_calling)
    forge_before = SubsystemHealthStateEnum(forge_entry.status)
    projects = await load_console_projects(session=session)
    intents = await list_scope_intent_records(
        database=database,
        filters=ScopeProvisionIntentsFilter(limit=100, offset=0),
    )
    newest_confirmed_ms: dict[str, int] = {}
    for rec in intents.items:
        if rec.status == ScopeProvisionIntentStatusEnum.CONFIRMED:
            newest_confirmed_ms[rec.project_id] = max(
                rec.created_at_ms, newest_confirmed_ms.get(rec.project_id, 0)
            )
    # A later confirmed attempt settles the project, so older unfinished attempts no longer count.
    uncertain_count = sum(
        1
        for rec in intents.items
        if rec.status != ScopeProvisionIntentStatusEnum.CONFIRMED
        and rec.created_at_ms >= newest_confirmed_ms.get(rec.project_id, 0)
    )
    steps: list[ConsoleDoctorStepResult] = [
        ConsoleDoctorStepResult(
            name="project_inventory",
            status=(
                DoctorReceiptStatusEnum.SUCCEEDED if projects else DoctorReceiptStatusEnum.SKIPPED
            ),
            reasonCode=(
                SubsystemDiagnosticReasonEnum.OK
                if projects
                else SubsystemDiagnosticReasonEnum.NO_ACTIVE_PROJECT
            ),
            detail=bound_doctor_text(
                text=f"Discovered {len(projects)} registered Console project(s)."
            ),
        ),
        ConsoleDoctorStepResult(
            name="scope_intent_audit",
            status=(
                DoctorReceiptStatusEnum.DEGRADED
                if uncertain_count > 0 or intents.corrupted_count > 0
                else DoctorReceiptStatusEnum.SUCCEEDED
            ),
            reasonCode=(
                SubsystemDiagnosticReasonEnum.SCOPE_UNCERTAIN
                if uncertain_count > 0 or intents.corrupted_count > 0
                else SubsystemDiagnosticReasonEnum.OK
            ),
            detail=bound_doctor_text(
                text=(
                    f"Inspected {intents.total_count} scope intent(s): "
                    f"{uncertain_count} unresolved, {intents.corrupted_count} corrupted."
                )
            ),
        ),
    ]
    cleaned_project = project_id.strip() if project_id is not None and project_id.strip() else None
    ensure_failed = False
    ensure_offline = False
    if cleaned_project is not None:
        try:
            ensured = await ConsoleProjectScopeApplication(
                database=database,
                lock_registry=lock_registry,
                forge_calling=forge_calling,
            ).ensure_scope(project_id=cleaned_project)
            steps.append(
                ConsoleDoctorStepResult(
                    name="ensure_project_scope",
                    status=DoctorReceiptStatusEnum.SUCCEEDED,
                    reasonCode=SubsystemDiagnosticReasonEnum.OK,
                    detail=bound_doctor_text(
                        text=(
                            f"Forge holds workspace {ensured.workspace_id} for project "
                            f"'{cleaned_project}' (rev={ensured.workspace_revision})."
                        )
                    ),
                )
            )
        except BaseExcept as error:
            ensure_failed = True
            ensure_reason, ensure_offline = _classify_ensure_scope_error(error=error)
            steps.append(
                ConsoleDoctorStepResult(
                    name="ensure_project_scope",
                    status=DoctorReceiptStatusEnum.FAILED,
                    reasonCode=ensure_reason,
                    detail=bound_doctor_text(
                        text=(
                            f"ensure-scope failed for '{cleaned_project}': "
                            f"{error.code} ({error.message})."
                        )
                    ),
                )
            )

    if forge_before == SubsystemHealthStateEnum.OFFLINE or ensure_offline:
        receipt_status = DoctorReceiptStatusEnum.FAILED
        after_state = SubsystemHealthStateEnum.OFFLINE
        summary = "Forge is offline during scope verification."
    elif ensure_failed:
        receipt_status = DoctorReceiptStatusEnum.FAILED
        after_state = SubsystemHealthStateEnum.DEGRADED
        summary = f"Workspace scope verification failed for project '{cleaned_project}'."
    elif (
        uncertain_count > 0
        or intents.corrupted_count > 0
        or forge_before == SubsystemHealthStateEnum.DEGRADED
    ):
        receipt_status = DoctorReceiptStatusEnum.DEGRADED
        after_state = SubsystemHealthStateEnum.DEGRADED
        summary = "Workspace scope summary detected a degraded Forge or unresolved intents."
    else:
        receipt_status = DoctorReceiptStatusEnum.SUCCEEDED
        after_state = SubsystemHealthStateEnum.HEALTHY
        summary = f"Verified {len(projects)} Console project scope(s) cleanly."
    return ConsoleDoctorReceiptResponse(
        receiptId=receipt_id,
        action=DoctorActionKindEnum.VERIFY_WORKSPACE_SCOPE,
        idempotent=True,
        status=receipt_status,
        subsystem=SubsystemIdEnum.CORE_FORGE,
        beforeStatus=forge_before,
        afterStatus=after_state,
        summary=bound_doctor_text(text=summary),
        executedAtMs=now_epoch_ms(),
        steps=steps,
        recommendedCommands=[],
    )


async def run_reconcile_notifications(
    *,
    receipt_id: str,
    redis_pool: RedisConnectionPool,
    reconciler: ConsoleNotificationReconciler,
    recipient_id: str,
    authorization: str | None,
) -> ConsoleDoctorReceiptResponse:
    """Reconcile missed notifications and drain failed-write retries via ConsoleNotificationReconciler.

    Args:
        receipt_id: Derived execution receipt identifier.
        redis_pool: Shared Redis connection pool.
        reconciler: Application-scoped screenless notification reconciler.
        recipient_id: Local OS account recipient identifier.
        authorization: Optional explicit Orchestration bearer authorization header.
    Return:
        Structured ConsoleDoctorReceiptResponse reporting before/after aux_notifications state.
    """
    before_entry = await probe_aux_notifications(
        redis_pool=redis_pool,
        reconciler=reconciler,
    )
    reconciler.register_recipient(recipient_id=recipient_id, authorization=authorization)
    resolved_count = await reconciler.run_once()
    after_entry = await probe_aux_notifications(
        redis_pool=redis_pool,
        reconciler=reconciler,
    )
    pending_after = reconciler.pending_retry_count()
    after_state = SubsystemHealthStateEnum(after_entry.status)
    steps: list[ConsoleDoctorStepResult] = [
        ConsoleDoctorStepResult(
            name="notification_reconcile_pass",
            status=doctor_status_from_health(state=after_state),
            reasonCode=SubsystemDiagnosticReasonEnum(after_entry.reason_code),
            detail=bound_doctor_text(
                text=(
                    f"Notification reconciler completed pass (resolved={resolved_count}, "
                    f"pendingRetries={pending_after}, status={after_state.value})."
                )
            ),
        )
    ]
    commands = ["redis-cli ping"] if after_state == SubsystemHealthStateEnum.OFFLINE else []
    return ConsoleDoctorReceiptResponse(
        receiptId=receipt_id,
        action=DoctorActionKindEnum.RECONCILE_NOTIFICATIONS,
        idempotent=True,
        status=doctor_status_from_health(state=after_state),
        subsystem=SubsystemIdEnum.AUX_NOTIFICATIONS,
        beforeStatus=SubsystemHealthStateEnum(before_entry.status),
        afterStatus=after_state,
        summary=bound_doctor_text(text=after_entry.summary),
        executedAtMs=now_epoch_ms(),
        steps=steps,
        recommendedCommands=commands,
    )
