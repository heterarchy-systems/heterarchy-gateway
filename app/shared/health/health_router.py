"""Gateway liveness, readiness, and heartbeat routes."""

from collections.abc import Awaitable, Callable
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Response, status
from sqlalchemy.exc import SQLAlchemyError

from app.shared.base_schema import LivenessResponse
from app.shared.health.health_schema import (
    HealthChecks,
    HealthHeartbeatResponse,
    HealthLiveResponse,
    HealthReadyResponse,
)
from app.shared.ingredient_element.gateway.console_system_health_enums import (
    HealthCheckStatusEnum,
)
from app.shared.types.http_types import (
    ResponseModelDefinition,
    ResponseModels,
    build_response_models,
)

_HEALTH_READY_RESPONSES: ResponseModels = build_response_models(
    definitions=(
        ResponseModelDefinition(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            model=HealthReadyResponse,
        ),
    )
)

_HEALTH_HEARTBEAT_RESPONSES: ResponseModels = build_response_models(
    definitions=(
        ResponseModelDefinition(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            model=HealthHeartbeatResponse,
        ),
    )
)


def create_health_router(
    check_database: Callable[[], Awaitable[None]],
    check_redis: Callable[[], Awaitable[HealthCheckStatusEnum]],
    check_local_auth: Callable[[], HealthCheckStatusEnum],
) -> APIRouter:
    """Create probe routes verifying PostgreSQL, Redis PING, and local auth token readiness.

    Args:
        check_database: Async database connectivity check callable.
        check_redis: Async Redis connectivity check returning ok, disabled, or unavailable.
        check_local_auth: Sync local auth token-file readiness check callable.
    Return:
        Configured FastAPI health APIRouter.
    """
    router = APIRouter(tags=["health"])

    async def collect_checks() -> HealthChecks:
        try:
            await check_database()
            db_status: Literal["ok", "unavailable"] = "ok"
        except SQLAlchemyError, OSError, TimeoutError:
            db_status = "unavailable"
        redis_status = await check_redis()
        auth_status = check_local_auth()
        checks = HealthChecks(database=db_status, redis=redis_status, local_auth=auth_status)
        return checks

    def is_ready(checks: HealthChecks) -> bool:
        ready = (
            checks.database == "ok"
            and checks.redis != "unavailable"
            and checks.local_auth != "unavailable"
        )
        return ready

    @router.get("/healthz", response_model=LivenessResponse, include_in_schema=False)
    async def healthz_route() -> LivenessResponse:
        """Serve the legacy liveness payload for existing clients."""
        result = LivenessResponse(status="alive", request_id=str(uuid4()))
        return result

    @router.get("/health/live", response_model=HealthLiveResponse)
    async def health_live() -> HealthLiveResponse:
        """Report that the Gateway process is serving requests."""
        result = HealthLiveResponse(status="ok")
        return result

    @router.get(
        "/health/ready",
        response_model=HealthReadyResponse,
        responses=_HEALTH_READY_RESPONSES,
    )
    async def health_ready(response: Response) -> HealthReadyResponse:
        """Check whether PostgreSQL, Redis, and required local auth tokens are ready."""
        checks = await collect_checks()
        if not is_ready(checks):
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            not_ready = HealthReadyResponse(status="not_ready")
            return not_ready
        ready = HealthReadyResponse(status="ready")
        return ready

    @router.get(
        "/health/heartbeat",
        response_model=HealthHeartbeatResponse,
        responses=_HEALTH_HEARTBEAT_RESPONSES,
    )
    async def health_heartbeat(response: Response) -> HealthHeartbeatResponse:
        """Report Gateway readiness and PostgreSQL, Redis, and local auth check results."""
        checks = await collect_checks()
        if not is_ready(checks):
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            unavailable = HealthHeartbeatResponse(
                status="not_ready",
                checks=checks,
            )
            return unavailable
        healthy = HealthHeartbeatResponse(
            status="ready",
            checks=checks,
        )
        return healthy

    return router
