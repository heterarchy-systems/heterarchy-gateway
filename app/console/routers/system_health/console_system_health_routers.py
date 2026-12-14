"""HTTP route entry points for S5 degraded-mode subsystem health and 1-click Doctor playbooks."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.application.system_health.console_doctor_playbook_app import (
    ConsoleDoctorPlaybookApplication,
)
from app.console.application.system_health.console_subsystem_probes_app import (
    ConsoleSystemHealthApplication,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.system_health.console_system_health_schema import (
    ConsoleDoctorActionRequest,
    ConsoleDoctorReceiptResponse,
    ConsoleSystemHealthQueryFilter,
    ConsoleSystemHealthResponse,
)
from app.console.utils.cli_utils import (
    ensure_local_cli_chat_request,
    explicit_orchestration_authorization,
)
from app.console.utils.notification_recovery_utils import local_notification_recipient_id
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-system-health"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/system-health",
    response_model=ConsoleSystemHealthResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_console_system_health_route(
    request: Request,
    filters: Annotated[ConsoleSystemHealthQueryFilter, Query()],
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    alexandria_calling: FromDishka[AlexandriaCalling],
    runner_calling: FromDishka[RunnerCalling],
    reconciler: FromDishka[ConsoleNotificationReconciler],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
    session: FromDishka[AsyncSession],
) -> ConsoleSystemHealthResponse:
    """Return separated Core-vs-Auxiliary Console health isolating auxiliary degradation.

    Args:
        request: Incoming FastAPI HTTP request.
        filters: Optional query filter carrying active ``projectId``.
        forge_calling: Request-scoped Forge caller.
        orchestration_calling: Request-scoped Orchestration caller.
        alexandria_calling: Pooled Alexandria caller.
        runner_calling: Pooled local heterarchy-runner caller.
        reconciler: Application-scoped notification reconciler.
        runtime_settings: Bound GatewayRuntimeSettings carrying Redis URL.
        redis_pool: Shared Redis connection pool.
        session: Request-scoped Console database session.
    Return:
        ConsoleSystemHealthResponse with separated core and auxiliary statuses.
    """
    validated = checked_query_filter(request=request, filters=filters)
    result = await ConsoleSystemHealthApplication(
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        alexandria_calling=alexandria_calling,
        runner_calling=runner_calling,
        reconciler=reconciler,
        redis_url=runtime_settings.redis_url,
        redis_pool=redis_pool,
        session=session,
    ).read_system_health(project_id=validated.project_id)
    return result


@router.post(
    "/doctor/run",
    response_model=ConsoleDoctorReceiptResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def run_console_doctor_playbook_route(
    request: Request,
    payload: ConsoleDoctorActionRequest,
    database: FromDishka[ConsoleDatabase],
    lock_registry: FromDishka[KeyedProjectLockRegistry],
    session: FromDishka[AsyncSession],
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    alexandria_calling: FromDishka[AlexandriaCalling],
    reconciler: FromDishka[ConsoleNotificationReconciler],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleDoctorReceiptResponse:
    """Execute one idempotent 1-click Doctor playbook and return a structured execution receipt.

    Args:
        request: Incoming FastAPI HTTP request.
        payload: Strict ConsoleDoctorActionRequest selecting action and optional project/requestId.
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped project lock registry.
        session: Request-scoped Console database session.
        forge_calling: Request-scoped Forge caller.
        orchestration_calling: Request-scoped Orchestration caller.
        alexandria_calling: Pooled Alexandria caller.
        reconciler: Application-scoped notification reconciler.
        runtime_settings: Bound GatewayRuntimeSettings carrying Redis URL.
        redis_pool: Shared Redis connection pool.
    Return:
        ConsoleDoctorReceiptResponse summarizing before/after health, steps, and commands.
    """
    result = await ConsoleDoctorPlaybookApplication(
        database=database,
        lock_registry=lock_registry,
        session=session,
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        alexandria_calling=alexandria_calling,
        reconciler=reconciler,
        redis_url=runtime_settings.redis_url,
        redis_pool=redis_pool,
    ).execute_action(
        request=payload,
        recipient_id=local_notification_recipient_id(),
        authorization=explicit_orchestration_authorization(request=request),
    )
    return result
