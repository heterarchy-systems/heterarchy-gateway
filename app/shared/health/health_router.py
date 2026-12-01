"""Gateway liveness, readiness, and heartbeat routes."""

from collections.abc import Awaitable, Callable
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


def create_health_router(check_database: Callable[[], Awaitable[None]]) -> APIRouter:
    """Create probe routes using the Gateway's configured database owner.

    Args:
        check_database: Async database connectivity check callable.
    Return:
        Configured FastAPI health APIRouter.
    """
    router = APIRouter(tags=["health"])

    async def database_is_ready() -> bool:
        try:
            await check_database()
        except SQLAlchemyError, OSError, TimeoutError:
            result = False
            return result
        result = True
        return result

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
        """Check whether the Gateway can reach Console storage."""
        if not await database_is_ready():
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
        """Report Gateway readiness and the database probe result."""
        if not await database_is_ready():
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            unavailable = HealthHeartbeatResponse(
                status="not_ready",
                checks=HealthChecks(database="unavailable"),
            )
            return unavailable
        healthy = HealthHeartbeatResponse(
            status="ready",
            checks=HealthChecks(database="ok"),
        )
        return healthy

    return router
