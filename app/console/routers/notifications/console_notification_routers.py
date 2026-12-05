"""HTTP and SSE routes for Console Redis Pub/Sub notifications and 3-day history."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse

from app.console.application.notifications.console_notification_app import (
    ConsoleNotificationApplication,
)
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.application.notifications.console_notification_relay import (
    open_notification_pubsub_response,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationListResponse,
    ConsoleNotificationMutationResponse,
    PublishConsoleNotificationRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.console.utils.notification_recovery_utils import extract_recipient_id_from_headers
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.types.http_types import build_sse_stream_responses

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-notifications"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


def _recipient_id_from_request(*, request: Request) -> str | None:
    """Derive the isolated opaque recipient scope from explicit request authorization headers.

    Args:
        request: Incoming FastAPI HTTP request.
    Return:
        Opaque recipient identifier or None for default unscoped local mode.
    """
    recipient_id = extract_recipient_id_from_headers(
        orchestration_authorization=request.headers.get("x-orchestration-authorization"),
        authorization=request.headers.get("authorization"),
    )
    return recipient_id


def _explicit_authorization_from_request(*, request: Request) -> str | None:
    """Extract the explicit Orchestration authorization header for reconciler registration.

    Args:
        request: Incoming FastAPI HTTP request.
    Return:
        Explicit bearer header string when provided, else None.
    """
    raw = request.headers.get("x-orchestration-authorization") or request.headers.get(
        "authorization"
    )
    cleaned = raw.strip() if raw is not None and raw.strip() else None
    return cleaned


@router.get(
    "/notifications",
    response_model=ConsoleNotificationListResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_console_notifications_route(
    request: Request,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    orchestration_calling: FromDishka[OrchestrationCalling],
    reconciler: FromDishka[ConsoleNotificationReconciler],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationListResponse:
    """List active Console notifications within the 3-day Redis TTL window."""
    recipient_id = _recipient_id_from_request(request=request)
    reconciler.register_recipient(
        recipient_id=recipient_id,
        authorization=_explicit_authorization_from_request(request=request),
    )
    result = await ConsoleNotificationApplication(
        redis_url=runtime_settings.redis_url,
        orchestration_calling=orchestration_calling,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    ).list_notifications()
    return result


@router.post(
    "/notifications",
    response_model=ConsoleNotificationItem,
    status_code=status.HTTP_201_CREATED,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def publish_console_notification_route(
    request: Request,
    payload: PublishConsoleNotificationRequest,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
) -> ConsoleNotificationItem:
    """Persist a notification with 3-day Redis TTL and broadcast over Redis Pub/Sub."""
    recipient_id = _recipient_id_from_request(request=request)
    result = await ConsoleNotificationApplication(
        redis_url=runtime_settings.redis_url,
        recipient_id=recipient_id,
    ).publish_notification(request=payload)
    return result


@router.post(
    "/notifications/read-all",
    response_model=ConsoleNotificationMutationResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def mark_all_console_notifications_read_route(
    request: Request,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationMutationResponse:
    """Mark all active notifications read in Redis and broadcast READ_ALL."""
    recipient_id = _recipient_id_from_request(request=request)
    result = await ConsoleNotificationApplication(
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
    request: Request,
    notification_id: str,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationMutationResponse:
    """Mark one notification read in Redis and broadcast UPDATED."""
    recipient_id = _recipient_id_from_request(request=request)
    result = await ConsoleNotificationApplication(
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
    request: Request,
    notification_id: str,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    redis_pool: FromDishka[RedisConnectionPool],
) -> ConsoleNotificationMutationResponse:
    """Delete one notification from Redis and broadcast DELETED."""
    recipient_id = _recipient_id_from_request(request=request)
    result = await ConsoleNotificationApplication(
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
    request: Request,
    runtime_settings: FromDishka[GatewayRuntimeSettings],
) -> ConsoleNotificationMutationResponse:
    """Clear all stored Console notifications from Redis and broadcast CLEARED."""
    recipient_id = _recipient_id_from_request(request=request)
    result = await ConsoleNotificationApplication(
        redis_url=runtime_settings.redis_url,
        recipient_id=recipient_id,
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
    recipient_id = _recipient_id_from_request(request=request)
    reconciler.register_recipient(
        recipient_id=recipient_id,
        authorization=_explicit_authorization_from_request(request=request),
    )
    result = open_notification_pubsub_response(
        redis_url=runtime_settings.redis_url,
        orchestration_calling=orchestration_calling,
        recipient_id=recipient_id,
        redis_pool=redis_pool,
    )
    return result
