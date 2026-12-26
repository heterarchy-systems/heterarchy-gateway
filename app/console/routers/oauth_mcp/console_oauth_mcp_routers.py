"""Typed HTTP route entry points for OAuth 2.0 discovery/registration/token and Streamable HTTP MCP."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.inner_dto.console_oauth_mcp_dto import OAuthAuthorizeInput
from app.console.application.oauth_mcp.console_mcp_rpc_app import (
    ConsoleMcpInfoApplication,
    ConsoleMcpRpcApplication,
)
from app.console.application.oauth_mcp.console_oauth_mcp_app import (
    ConsoleOAuthFlowApplication,
    ConsoleOAuthMetadataApplication,
    ConsoleOAuthStatusApplication,
)
from app.console.application.oauth_mcp.console_oauth_mcp_store import access_token_is_active
from app.console.application.runtime.console_runtime_settings_app import (
    load_configured_public_domain,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpEndpointInfoResponse,
    McpJsonRpcResponse,
    OAuthAuthorizationServerMetadata,
    OAuthClientRegistrationRequest,
    OAuthClientRegistrationResponse,
    OAuthMcpStatusResponse,
    OAuthProtectedResourceMetadata,
    OAuthTokenResponse,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request, is_direct_local_request
from app.console.utils.oauth_http_utils import (
    build_authorize_http_response,
    build_mcp_info_context,
    build_mcp_info_http_response,
    build_mcp_rpc_http_response,
    build_token_http_response,
    enforce_public_rate_limit,
    extract_token_request_context,
    read_mcp_request_context,
    resolve_effective_mcp_origin,
    resolve_public_origin,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.console_filter import OAuthAuthorizeQueryFilter
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    OAuthRateLimitBudgetEnum,
    OAuthRedisKeyEnum,
)
from app.shared.redis.redis_coordination import RedisCoordinationStore
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings

router = APIRouter(tags=["oauth-mcp"], route_class=DishkaRoute)


@router.get(
    "/.well-known/oauth-protected-resource",
    response_model=OAuthProtectedResourceMetadata,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def protected_resource_route(
    request: Request,
    session: FromDishka[AsyncSession],
) -> OAuthProtectedResourceMetadata:
    """Return RFC 9728 protected resource metadata."""
    configured_domain = await load_configured_public_domain(session=session)
    origin = resolve_effective_mcp_origin(
        request=request,
        configured_public_domain=configured_domain,
    )
    result = ConsoleOAuthMetadataApplication().protected_resource_metadata(origin=origin)
    return result


@router.get(
    "/.well-known/oauth-protected-resource/mcp",
    response_model=OAuthProtectedResourceMetadata,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def protected_resource_mcp_route(
    request: Request,
    session: FromDishka[AsyncSession],
) -> OAuthProtectedResourceMetadata:
    """Return RFC 9728 protected resource metadata for the MCP endpoint."""
    configured_domain = await load_configured_public_domain(session=session)
    origin = resolve_effective_mcp_origin(
        request=request,
        configured_public_domain=configured_domain,
    )
    result = ConsoleOAuthMetadataApplication().protected_resource_metadata(origin=origin)
    return result


@router.get(
    "/.well-known/oauth-authorization-server",
    response_model=OAuthAuthorizationServerMetadata,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def authorization_server_route(
    request: Request,
    session: FromDishka[AsyncSession],
) -> OAuthAuthorizationServerMetadata:
    """Return RFC 8414 authorization server metadata."""
    configured_domain = await load_configured_public_domain(session=session)
    origin = resolve_effective_mcp_origin(
        request=request,
        configured_public_domain=configured_domain,
    )
    result = ConsoleOAuthMetadataApplication().authorization_server_metadata(origin=origin)
    return result


@router.get(
    "/.well-known/openid-configuration",
    response_model=OAuthAuthorizationServerMetadata,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def openid_configuration_route(
    request: Request,
    session: FromDishka[AsyncSession],
) -> OAuthAuthorizationServerMetadata:
    """Return OpenID Connect discovery / RFC 8414 authorization server metadata."""
    configured_domain = await load_configured_public_domain(session=session)
    origin = resolve_effective_mcp_origin(
        request=request,
        configured_public_domain=configured_domain,
    )
    result = ConsoleOAuthMetadataApplication().authorization_server_metadata(origin=origin)
    return result


@router.post(
    "/oauth/register",
    response_model=OAuthClientRegistrationResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def register_client_route(
    payload: OAuthClientRegistrationRequest,
    request: Request,
    session: FromDishka[AsyncSession],
    coordination_store: FromDishka[RedisCoordinationStore],
) -> OAuthClientRegistrationResponse:
    """Register a dynamic OAuth 2.0 client (RFC 7591)."""
    await enforce_public_rate_limit(
        request=request,
        coordination_store=coordination_store,
        key_prefix=OAuthRedisKeyEnum.RATE_LIMIT_REGISTER_PREFIX,
        limit=int(OAuthRateLimitBudgetEnum.REGISTER_LIMIT),
        window_seconds=int(OAuthRateLimitBudgetEnum.WINDOW_SECONDS),
    )
    result = await ConsoleOAuthFlowApplication(
        session=session,
        coordination_store=coordination_store,
    ).register_client(request=payload)
    return result


@router.get(
    "/oauth/authorize",
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def authorize_route(
    request: Request,
    filters: Annotated[OAuthAuthorizeQueryFilter, Query()],
    session: FromDishka[AsyncSession],
    coordination_store: FromDishka[RedisCoordinationStore],
) -> StreamingResponse:
    """Issue an OAuth 2.0 authorization code or redirect to the registered redirect_uri."""
    await enforce_public_rate_limit(
        request=request,
        coordination_store=coordination_store,
        key_prefix=OAuthRedisKeyEnum.RATE_LIMIT_AUTHORIZE_PREFIX,
        limit=int(OAuthRateLimitBudgetEnum.AUTHORIZE_LIMIT),
        window_seconds=int(OAuthRateLimitBudgetEnum.WINDOW_SECONDS),
    )
    configured_domain = await load_configured_public_domain(session=session)
    effective_origin = resolve_effective_mcp_origin(
        request=request,
        configured_public_domain=configured_domain,
    )
    request_origin = resolve_public_origin(request=request)
    authorize_input = OAuthAuthorizeInput(
        client_id=filters.client_id,
        redirect_uri=filters.redirect_uri,
        response_type=filters.response_type,
        state=filters.state,
        code_challenge=filters.code_challenge,
        code_challenge_method=filters.code_challenge_method,
        scope=filters.scope,
        resource=filters.resource,
        allowed_resources=(f"{effective_origin}/mcp", f"{request_origin}/mcp"),
    )
    outcome = await ConsoleOAuthFlowApplication(
        session=session,
        coordination_store=coordination_store,
    ).authorize(
        authorize_input=authorize_input,
        is_direct_local=is_direct_local_request(request=request),
    )
    result = build_authorize_http_response(outcome=outcome)
    return result


@router.post(
    "/oauth/token",
    response_model=OAuthTokenResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def token_route(
    request: Request,
    response: Response,
    session: FromDishka[AsyncSession],
    coordination_store: FromDishka[RedisCoordinationStore],
) -> OAuthTokenResponse | StreamingResponse:
    """Exchange an authorization code, refresh token, or client credentials for bearer tokens."""
    await enforce_public_rate_limit(
        request=request,
        coordination_store=coordination_store,
        key_prefix=OAuthRedisKeyEnum.RATE_LIMIT_TOKEN_PREFIX,
        limit=int(OAuthRateLimitBudgetEnum.TOKEN_LIMIT),
        window_seconds=int(OAuthRateLimitBudgetEnum.WINDOW_SECONDS),
    )
    context = await extract_token_request_context(request=request)
    outcome = await ConsoleOAuthFlowApplication(
        session=session,
        coordination_store=coordination_store,
    ).exchange_token(context=context)
    result = build_token_http_response(outcome=outcome, response=response)
    return result


@router.get(
    "/mcp",
    response_model=McpEndpointInfoResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def mcp_info_route(
    request: Request,
    session: FromDishka[AsyncSession],
) -> McpEndpointInfoResponse | StreamingResponse:
    """Return Streamable HTTP MCP endpoint metadata or 405 for SSE-only GET requests."""
    configured_domain = await load_configured_public_domain(session=session)
    context = build_mcp_info_context(
        request=request,
        configured_public_domain=configured_domain,
    )
    outcome = ConsoleMcpInfoApplication().inspect_info(context=context)
    result = build_mcp_info_http_response(outcome=outcome)
    return result


@router.post(
    "/mcp",
    response_model=McpJsonRpcResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def mcp_rpc_route(
    request: Request,
    session: FromDishka[AsyncSession],
    database: FromDishka[ConsoleDatabase],
    lock_registry: FromDishka[KeyedProjectLockRegistry],
    orchestration_calling: FromDishka[OrchestrationCalling],
    forge_calling: FromDishka[ForgeCalling],
    schedule_runner: FromDishka[ConsoleScheduleRunner],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    coordination_store: FromDishka[RedisCoordinationStore],
    cache_store: FromDishka[RedisCacheStore],
) -> McpJsonRpcResponse | StreamingResponse:
    """Execute one Streamable HTTP MCP JSON-RPC 2.0 request."""
    scheme, _, raw_token = request.headers.get("authorization", "").partition(" ")
    presented_token = raw_token.strip() if scheme.lower() == "bearer" else ""
    verified_bearer = bool(
        presented_token and await access_token_is_active(session=session, token=presented_token)
    )
    await enforce_public_rate_limit(
        request=request,
        coordination_store=coordination_store,
        key_prefix=OAuthRedisKeyEnum.RATE_LIMIT_MCP_PREFIX,
        limit=int(OAuthRateLimitBudgetEnum.MCP_POST_LIMIT),
        window_seconds=int(OAuthRateLimitBudgetEnum.WINDOW_SECONDS),
        prefer_bearer_subject=verified_bearer,
    )
    configured_domain = await load_configured_public_domain(session=session)
    context = await read_mcp_request_context(
        request=request,
        configured_public_domain=configured_domain,
    )
    outcome = await ConsoleMcpRpcApplication(
        session=session,
        orchestration_calling=orchestration_calling,
        forge_calling=forge_calling,
        schedule_runner=schedule_runner,
        database=database,
        lock_registry=lock_registry,
        cache_store=cache_store,
        mcp_require_oauth=runtime_settings.mcp_require_oauth,
        broker_probe_loopback_host=runtime_settings.broker_probe_loopback_host,
    ).dispatch_rpc(context=context)
    result = build_mcp_rpc_http_response(outcome=outcome)
    return result


@router.get(
    "/diagnostics/console/oauth-mcp-status",
    response_model=OAuthMcpStatusResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def oauth_mcp_status_route(
    request: Request,
    session: FromDishka[AsyncSession],
) -> OAuthMcpStatusResponse:
    """Return the OAuth 2.0 and Streamable HTTP MCP status snapshot for the console."""
    ensure_local_cli_chat_request(request=request)
    configured_domain = await load_configured_public_domain(session=session)
    origin = resolve_effective_mcp_origin(
        request=request,
        configured_public_domain=configured_domain,
    )
    result = await ConsoleOAuthStatusApplication(session=session).read_status(origin=origin)
    return result
