"""HTTP and SSE routes for Console Redis Pub/Sub notifications and 3-day history."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse

from app.console.application.notifications.console_notification_app import (
    ConsoleNotificationMutationApplication,
)
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.application.notifications.console_notification_relay import (
    open_notification_pubsub_response,
)
from app.console.application.notifications.console_notification_triage_app import (
    ConsoleNotificationQueryApplication,
    ConsoleNotificationTriageApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationListResponse,
    ConsoleNotificationMutationResponse,
    PublishConsoleNotificationRequest,
)
from app.console.schema.notifications.console_notification_triage_schema import (
    ConsoleNotificationListFilter,
    ConsoleNotificationTriageRequest,
    ConsoleNotificationTriageResponse,
)
from app.console.utils.cli_utils import (
    ensure_local_cli_chat_request,
    explicit_orchestration_authorization,
)
from app.console.utils.notification_key_utils import local_notification_recipient_id
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.types.http_types import build_sse_stream_responses
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-notifications"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/notifications",
    response_model=ConsoleNotificationListResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_console_notifications_route(
    request: Request,
    filters: Annotated[ConsoleNotificationListFilter, Query()],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    orchestration_calling: FromDishka[OrchestrationCalling],
    reconciler: FromDishka[ConsoleNotificationReconciler],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationListResponse:
    """List active Console notifications within 3-day Redis TTL with optional U2 triage filters.

    Args:
        request: Incoming FastAPI HTTP request.
        filters: Optional query filter for category, unreadOnly, includeArchived, and projectId.
        runtime_settings: Bound GatewayRuntimeSettings carrying Redis URL.
        orchestration_calling: Request-scoped Orchestration caller for missed-completion backfill.
        reconciler: Application-scoped notification reconciler.
        redis_pool: Shared Redis connection pool.
    Return:
        ConsoleNotificationListResponse containing matching newest-first items.
    """
    validated_filters = checked_query_filter(request=request, filters=filters)
    recipient_id = local_notification_recipient_id()
    reconciler.register_recipient(
        recipient_id=recipient_id,
        authorization=explicit_orchestration_authorization(request=request),
    )
    result = await ConsoleNotificationQueryApplication(
        redis_url=runtime_settings.redis_url,
        orchestration_calling=orchestration_calling,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    ).list_triaged_notifications(filters=validated_filters)
    return result


@router.post(
    "/notifications/triage",
    response_model=ConsoleNotificationTriageResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def triage_console_notifications_route(
    payload: ConsoleNotificationTriageRequest,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationTriageResponse:
    """Execute an atomic batch notification triage action (mark_read, mark_unread, archive).

    Args:
        payload: Strict ConsoleNotificationTriageRequest with action and target selectors.
        runtime_settings: Bound GatewayRuntimeSettings carrying Redis URL.
        redis_pool: Shared Redis connection pool.
    Return:
        ConsoleNotificationTriageResponse summarizing affected IDs, unread count, and revision.
    """
    recipient_id = local_notification_recipient_id()
    result = await ConsoleNotificationTriageApplication(
        redis_url=runtime_settings.redis_url,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    ).apply_triage(request=payload)
    return result


@router.post(
    "/notifications",
    response_model=ConsoleNotificationItem,
    status_code=status.HTTP_201_CREATED,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def publish_console_notification_route(
    payload: PublishConsoleNotificationRequest,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationItem:
    """Persist a notification with 3-day Redis TTL and broadcast over Redis Pub/Sub."""
    recipient_id = local_notification_recipient_id()
    result = await ConsoleNotificationMutationApplication(
        redis_url=runtime_settings.redis_url,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    ).publish_notification(request=payload)
    return result


@router.post(
    "/notifications/read-all",
    response_model=ConsoleNotificationMutationResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def mark_all_console_notifications_read_route(
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationMutationResponse:
    """Mark all active notifications read in Redis and broadcast READ_ALL."""
    recipient_id = local_notification_recipient_id()
    result = await ConsoleNotificationMutationApplication(
        redis_url=runtime_settings.redis_url,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    ).mark_all_read()
    return result


@router.post(
    "/notifications/{notification_id}/read",
    response_model=ConsoleNotificationMutationResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def mark_console_notification_read_route(
    notification_id: str,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationMutationResponse:
    """Mark one notification read in Redis and broadcast UPDATED."""
    recipient_id = local_notification_recipient_id()
    result = await ConsoleNotificationMutationApplication(
        redis_url=runtime_settings.redis_url,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    ).mark_read(notification_id=notification_id)
    return result


@router.delete(
    "/notifications/{notification_id}",
    response_model=ConsoleNotificationMutationResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_console_notification_route(
    notification_id: str,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationMutationResponse:
    """Delete one notification from Redis and broadcast DELETED."""
    recipient_id = local_notification_recipient_id()
    result = await ConsoleNotificationMutationApplication(
        redis_url=runtime_settings.redis_url,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    ).delete_notification(notification_id=notification_id)
    return result


@router.delete(
    "/notifications",
    response_model=ConsoleNotificationMutationResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def clear_console_notifications_route(
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationMutationResponse:
    """Clear all stored Console notifications from Redis and broadcast CLEARED."""
    recipient_id = local_notification_recipient_id()
    result = await ConsoleNotificationMutationApplication(
        redis_url=runtime_settings.redis_url,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    ).clear_all()
    return result


@router.get(
    "/notifications/stream",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
    responses=build_sse_stream_responses(
        description="SSE stream forwarding live Redis Pub/Sub Console notification frames.",
        error_responses=CONSOLE_ERROR_RESPONSES,
    ),
)
async def stream_console_notifications_route(
    request: Request,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    orchestration_calling: FromDishka[OrchestrationCalling],
    reconciler: FromDishka[ConsoleNotificationReconciler],
    redis_pool: FromDishka[RedisConnectionPool],
) -> StreamingResponse:
    """Open an SSE stream relaying live Redis Pub/Sub notification frames."""
    recipient_id = local_notification_recipient_id()
    reconciler.register_recipient(
        recipient_id=recipient_id,
        authorization=explicit_orchestration_authorization(request=request),
    )
    result = open_notification_pubsub_response(
        redis_url=runtime_settings.redis_url,
        orchestration_calling=orchestration_calling,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    )
    return result
