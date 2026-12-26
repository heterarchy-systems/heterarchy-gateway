"""Typed HTTP entry point for the Mixed workspace-skills route."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.mixed_module.exceptions.mixed_exceptions import (
    MIXED_WORKSPACE_SKILLS_RESPONSES,
    MixedDependencyFailureResponse,
)
from app.mixed_module.schema.mixed_workspace_skills_schema import (
    MixedWorkspaceSkillsResponse,
)
from app.mixed_module.utils.mixed_skills_route_utils import MixedSkillsRouteExecutor
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.filter_module.mixed_module_filter import (
    MixedWorkspaceSkillsFilter,
)
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.tracing.request_trace import TraceStore

router = APIRouter(prefix="/mixed", tags=["mixed-module"], route_class=DishkaRoute)


@router.get(
    "/workspace-skills",
    response_model=MixedWorkspaceSkillsResponse | MixedDependencyFailureResponse,
    status_code=status.HTTP_200_OK,
    responses=MIXED_WORKSPACE_SKILLS_RESPONSES,
)
async def mixed_workspace_skills_route(
    request: Request,
    filters: Annotated[MixedWorkspaceSkillsFilter, Query()],
    response: Response,
    forge_calling: FromDishka[ForgeCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    trace_store: FromDishka[TraceStore],
    session: FromDishka[AsyncSession],
    cache_store: FromDishka[RedisCacheStore],
) -> MixedWorkspaceSkillsResponse | MixedDependencyFailureResponse:
    """Return read-only SKILL.md frontmatter metadata for workspace and global skills.

    Args:
        request: Incoming HTTP request retaining raw query parameters.
        filters: Optional ``workspaceId`` query selector.
        response: HTTP response carrying trace and preserved failure status.
        forge_calling: Request-scoped Forge caller when resolving a workspace root.
        runtime_settings: Configured safe global/plugin skill roots and deadlines.
        trace_store: Bounded request trace storage.
        session: Open async console database session for local Console project lookup.
        cache_store: Shared RedisCacheStore for mtime-keyed skill catalog caching.
    Return:
        Validated skills catalog or preserved dependency failure response.
    """
    result = await MixedSkillsRouteExecutor(
        forge_calling=forge_calling,
        runtime_settings=runtime_settings,
        trace_store=trace_store,
        session=session,
        cache_store=cache_store,
    ).execute_workspace_skills(
        request=request,
        response=response,
        filters=filters,
    )
    return result
