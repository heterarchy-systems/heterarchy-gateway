"""Transport-free OAuth 2.0 metadata, dynamic registration, authorize, and token workflows."""

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.console_oauth_mcp_dto import (
    IssuedTokens,
    OAuthAuthorizeInput,
    OAuthAuthorizeResult,
    OAuthTokenRequestContext,
    OAuthTokenResult,
)
from app.console.application.oauth_mcp.console_mcp_tools_app import MCP_TOOL_NAMES
from app.console.application.oauth_mcp.console_oauth_mcp_store import (
    count_oauth_state,
    create_authorization_code,
    exchange_authorization_code,
    exchange_refresh_token,
    issue_client_credentials,
    load_client,
    register_client,
)
from app.console.application.runtime.console_runtime_settings_app import (
    load_configured_public_domain,
)
from app.console.exceptions.console_exceptions import (
    OAuthGrantError,
    console_bad_request_error,
    console_service_unavailable_error,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    MCP_SCOPES,
    OAuthAuthorizationServerMetadata,
    OAuthClientRegistrationRequest,
    OAuthClientRegistrationResponse,
    OAuthMcpStatusResponse,
    OAuthProtectedResourceMetadata,
    OAuthTokenResponse,
)
from app.console.utils.oauth_crypto_utils import (
    is_loopback_redirect,
    is_matching_mcp_resource,
    is_valid_oauth_redirect_uri,
    normalize_scope,
    verify_client_secret,
)
from app.console.utils.oauth_http_utils import (
    AUTH_SCHEME,
    redirect_with_params,
)
from app.console.utils.runtime_settings_utils import is_oauth_enabled_for_origin
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    SUPPORTED_AUTH_METHODS,
    OAuthGrantTypeEnum,
    OAuthMcpBudgetEnum,
    OAuthPkceMethodEnum,
)
from app.shared.redis.redis_coordination import RedisCoordinationStore
from app.shared.redis.resp_wire import RedisRespError

__all__ = [
    "ConsoleOAuthFlowApplication",
    "ConsoleOAuthMetadataApplication",
    "ConsoleOAuthStatusApplication",
    "build_authorization_server_metadata",
    "build_oauth_mcp_status",
    "build_protected_resource_metadata",
    "handle_oauth_authorize",
    "handle_oauth_token",
]


def build_protected_resource_metadata(*, origin: str) -> OAuthProtectedResourceMetadata:
    """Build RFC 9728 metadata for the MCP resource.

    Args:
        origin: Externally visible origin without trailing slash.
    Return:
        OAuthProtectedResourceMetadata.
    """
    result = OAuthProtectedResourceMetadata(
        resource=f"{origin}/mcp",
        authorization_servers=[origin],
        bearer_methods_supported=["header"],
        scopes_supported=list(MCP_SCOPES),
        resource_documentation=f"{origin}/docs",
    )
    return result


def build_authorization_server_metadata(*, origin: str) -> OAuthAuthorizationServerMetadata:
    """Build RFC 8414 authorization server metadata.

    Args:
        origin: Externally visible origin without trailing slash.
    Return:
        OAuthAuthorizationServerMetadata.
    """
    result = OAuthAuthorizationServerMetadata(
        issuer=origin,
        authorization_endpoint=f"{origin}/oauth/authorize",
        token_endpoint=f"{origin}/oauth/token",
        registration_endpoint=f"{origin}/oauth/register",
        scopes_supported=list(MCP_SCOPES),
        response_types_supported=["code"],
        grant_types_supported=[grant.value for grant in OAuthGrantTypeEnum],
        token_endpoint_auth_methods_supported=[method.value for method in SUPPORTED_AUTH_METHODS],
        code_challenge_methods_supported=[method.value for method in OAuthPkceMethodEnum],
    )
    return result


async def _check_authorize_client(
    *,
    session: AsyncSession,
    client_id: str,
    redirect_uri: str,
    is_direct_local: bool,
) -> None:
    """Prevent open redirects and unauthorized grants on /oauth/authorize.

    Args:
        session: Open async console database session.
        client_id: Requesting client id.
        redirect_uri: Requested redirect URI.
        is_direct_local: True only for direct non-forwarded local loopback calls.
    Return:
        None.
    Raises:
        HTTPException: Client is unknown/unauthorized or redirect target is not allowed.
    """
    client = await load_client(session=session, client_id=client_id) if client_id else None
    if client_id and client is None:
        raise console_bad_request_error(message="unknown client_id")
    if client is not None and OAuthGrantTypeEnum.AUTHORIZATION_CODE.value not in client.grant_types:
        raise console_bad_request_error(
            message="client is not authorized for authorization_code grant"
        )
    if not redirect_uri:
        if not is_direct_local:
            raise console_bad_request_error(
                message="redirect_uri and registered client_id are required for remote authorization"
            )
        return
    if not is_valid_oauth_redirect_uri(uri=redirect_uri):
        raise console_bad_request_error(
            message="redirect_uri is invalid or uses a disallowed scheme"
        )
    allowed = (
        redirect_uri in client.redirect_uris
        if client is not None
        else is_loopback_redirect(uri=redirect_uri)
    )
    if not allowed:
        raise console_bad_request_error(message="redirect_uri is not registered for this client_id")


async def handle_oauth_authorize(
    *,
    session: AsyncSession,
    authorize_input: OAuthAuthorizeInput,
    coordination_store: RedisCoordinationStore,
    is_direct_local: bool = True,
) -> OAuthAuthorizeResult:
    """Validate an OAuth 2.0 authorization request and compute a redirect or code receipt.

    Args:
        session: Open async console database session.
        authorize_input: Validated query parameters from the OAuth authorization route.
        coordination_store: Shared Redis coordination store for ephemeral PKCE codes.
        is_direct_local: True when invoked from direct local loopback without forwarding headers.
    Return:
        OAuthAuthorizeResult carrying redirect_location (if any), code, and state.
    """
    if authorize_input.response_type != "code":
        raise console_bad_request_error(message="unsupported_response_type")
    if not is_matching_mcp_resource(
        presented_resource=authorize_input.resource,
        allowed_resources=authorize_input.allowed_resources,
    ):
        raise console_bad_request_error(
            message="invalid_target: resource does not match this MCP endpoint"
        )
    await _check_authorize_client(
        session=session,
        client_id=authorize_input.client_id,
        redirect_uri=authorize_input.redirect_uri,
        is_direct_local=is_direct_local,
    )
    try:
        code = await create_authorization_code(
            client_id=authorize_input.client_id,
            redirect_uri=authorize_input.redirect_uri,
            scope=normalize_scope(raw=authorize_input.scope),
            code_challenge=authorize_input.code_challenge,
            code_challenge_method=authorize_input.code_challenge_method,
            coordination_store=coordination_store,
        )
    except (RedisRespError, OSError, TimeoutError) as error:
        raise console_service_unavailable_error(
            message="OAuth authorization code store is temporarily unavailable",
        ) from error
    location = (
        redirect_with_params(
            redirect_uri=authorize_input.redirect_uri,
            params={"code": code, "state": authorize_input.state},
        )
        if authorize_input.redirect_uri
        else None
    )
    result = OAuthAuthorizeResult(
        redirect_location=location,
        code=code,
        state=authorize_input.state,
    )
    return result


async def _grant_tokens(
    *,
    session: AsyncSession,
    params: dict[str, str],
    client_id: str,
    client_secret: str,
    coordination_store: RedisCoordinationStore,
) -> IssuedTokens:
    """Dispatch one OAuth 2.0 token grant.

    Args:
        session: Open async console database session.
        params: Parsed token parameters.
        client_id: Authenticated or presented client id.
        client_secret: Presented client secret.
        coordination_store: Shared Redis coordination store for atomic GETDEL redemption.
    Return:
        IssuedTokens.
    Raises:
        OAuthGrantError: The grant is unsupported or invalid.
    """
    grant_type = params.get("grant_type", "")
    client = await load_client(session=session, client_id=client_id) if client_id else None
    if client is not None:
        verify_client_secret(client=client, presented=client_secret)
    if grant_type == OAuthGrantTypeEnum.AUTHORIZATION_CODE.value:
        return await exchange_authorization_code(
            session=session,
            code=params.get("code", ""),
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=params.get("redirect_uri", ""),
            code_verifier=params.get("code_verifier", ""),
            coordination_store=coordination_store,
        )
    if grant_type == OAuthGrantTypeEnum.REFRESH_TOKEN.value:
        return await exchange_refresh_token(
            session=session,
            refresh_token=params.get("refresh_token", ""),
            client_id=client_id,
            client_secret=client_secret,
        )
    if grant_type != OAuthGrantTypeEnum.CLIENT_CREDENTIALS.value:
        raise OAuthGrantError(
            error="unsupported_grant_type",
            description=f"grant_type '{grant_type}'",
        )
    if client is None or client.secret_sha256 is None:
        raise OAuthGrantError(
            error="invalid_client",
            description="client_credentials requires a registered confidential client",
        )
    if OAuthGrantTypeEnum.CLIENT_CREDENTIALS.value not in client.grant_types:
        raise OAuthGrantError(
            error="unauthorized_client",
            description="client is not authorized for client_credentials grant",
        )
    result = await issue_client_credentials(
        session=session,
        client=client,
        scope=params.get("scope", ""),
    )
    return result


async def handle_oauth_token(
    *,
    session: AsyncSession,
    context: OAuthTokenRequestContext,
    coordination_store: RedisCoordinationStore,
) -> OAuthTokenResult:
    """Execute one OAuth 2.0 token exchange workflow from extracted HTTP context.

    Args:
        session: Open async console database session.
        context: Pre-parsed token request context.
        coordination_store: Shared Redis coordination store for atomic GETDEL redemption.
    Return:
        OAuthTokenResult carrying either tokens or an RFC 6749 error payload.
    """
    if context.malformed_error is not None:
        return OAuthTokenResult(
            tokens=None,
            error_code=context.malformed_error.error,
            error_description=context.malformed_error.description,
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    try:
        tokens = await _grant_tokens(
            session=session,
            params=context.params,
            client_id=context.client_id,
            client_secret=context.client_secret,
            coordination_store=coordination_store,
        )
    except OAuthGrantError as error:
        status_code = (
            status.HTTP_401_UNAUTHORIZED
            if error.error == "invalid_client"
            else status.HTTP_400_BAD_REQUEST
        )
        return OAuthTokenResult(
            tokens=None,
            error_code=error.error,
            error_description=error.description,
            status_code=status_code,
        )
    except (RedisRespError, OSError, TimeoutError) as error:
        raise console_service_unavailable_error(
            message="OAuth authorization code store is temporarily unavailable",
        ) from error
    result = OAuthTokenResult(
        tokens=OAuthTokenResponse(
            access_token=tokens.access_token,
            token_type=AUTH_SCHEME,
            expires_in=int(OAuthMcpBudgetEnum.ACCESS_TOKEN_TTL_SECONDS),
            scope=tokens.scope,
            refresh_token=tokens.refresh_token,
        ),
        error_code=None,
        error_description=None,
        status_code=status.HTTP_200_OK,
    )
    return result


async def build_oauth_mcp_status(
    *,
    session: AsyncSession,
    origin: str,
) -> OAuthMcpStatusResponse:
    """Build the OAuth 2.0 and Streamable HTTP MCP status snapshot for the console.

    Args:
        session: Open async console database session.
        origin: Externally visible origin without trailing slash.
    Return:
        OAuthMcpStatusResponse.
    """
    configured_domain = await load_configured_public_domain(session=session)
    effective_origin = configured_domain if configured_domain is not None else origin
    oauth_enabled = is_oauth_enabled_for_origin(
        origin=effective_origin,
        configured_public_domain=configured_domain,
    )
    clients_count, tokens_count = await count_oauth_state(session=session)
    result = OAuthMcpStatusResponse(
        protected_resource_url=f"{effective_origin}/.well-known/oauth-protected-resource/mcp",
        authorization_server_url=f"{effective_origin}/.well-known/oauth-authorization-server",
        mcp_endpoint_url=f"{effective_origin}/mcp",
        oauth_enabled=oauth_enabled,
        registered_clients_count=clients_count,
        active_tokens_count=tokens_count,
        supported_scopes=list(MCP_SCOPES),
        mcp_tools=list(MCP_TOOL_NAMES),
    )
    return result


class ConsoleOAuthMetadataApplication:
    """Build RFC 9728 and RFC 8414 OAuth 2.0 discovery metadata without stateful dependencies."""

    def protected_resource_metadata(self, *, origin: str) -> OAuthProtectedResourceMetadata:
        """Build RFC 9728 protected resource metadata.

        Args:
            origin: Externally visible origin without trailing slash.
        Return:
            OAuthProtectedResourceMetadata.
        """
        result = build_protected_resource_metadata(origin=origin)
        return result

    def authorization_server_metadata(self, *, origin: str) -> OAuthAuthorizationServerMetadata:
        """Build RFC 8414 authorization server metadata.

        Args:
            origin: Externally visible origin without trailing slash.
        Return:
            OAuthAuthorizationServerMetadata.
        """
        result = build_authorization_server_metadata(origin=origin)
        return result


class ConsoleOAuthStatusApplication:
    """Build the OAuth 2.0 and Streamable HTTP MCP console status snapshot."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind the required async database session.

        Args:
            session: Open async console database session.
        Return:
            None.
        """
        self._session = session

    async def read_status(self, *, origin: str) -> OAuthMcpStatusResponse:
        """Build the OAuth 2.0 and Streamable HTTP MCP status snapshot.

        Args:
            origin: Externally visible origin without trailing slash.
        Return:
            OAuthMcpStatusResponse.
        """
        result = await build_oauth_mcp_status(session=self._session, origin=origin)
        return result


class ConsoleOAuthFlowApplication:
    """Coordinate OAuth 2.0 dynamic registration, authorization, and token exchange workflows."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        coordination_store: RedisCoordinationStore,
    ) -> None:
        """Bind required request-scoped database session and Redis coordination store.

        Args:
            session: Open async console database session.
            coordination_store: Shared Redis coordination store for atomic PKCE codes.
        Return:
            None.
        """
        self._session = session
        self._coordination_store = coordination_store

    async def register_client(
        self,
        *,
        request: OAuthClientRegistrationRequest,
    ) -> OAuthClientRegistrationResponse:
        """Persist a dynamically registered RFC 7591 OAuth 2.0 client.

        Args:
            request: Validated dynamic client registration request.
        Return:
            OAuthClientRegistrationResponse.
        """
        result = await register_client(session=self._session, request=request)
        return result

    async def authorize(
        self,
        *,
        authorize_input: OAuthAuthorizeInput,
        is_direct_local: bool = True,
    ) -> OAuthAuthorizeResult:
        """Validate an OAuth 2.0 authorization request and issue a single-use code.

        Args:
            authorize_input: Validated query parameters from /oauth/authorize.
            is_direct_local: True when invoked from direct local loopback without forwarding headers.
        Return:
            OAuthAuthorizeResult.
        """
        result = await handle_oauth_authorize(
            session=self._session,
            authorize_input=authorize_input,
            coordination_store=self._coordination_store,
            is_direct_local=is_direct_local,
        )
        return result

    async def exchange_token(self, *, context: OAuthTokenRequestContext) -> OAuthTokenResult:
        """Execute an OAuth 2.0 token grant workflow.

        Args:
            context: Pre-parsed token request context.
        Return:
            OAuthTokenResult.
        """
        result = await handle_oauth_token(
            session=self._session,
            context=context,
            coordination_store=self._coordination_store,
        )
        return result
