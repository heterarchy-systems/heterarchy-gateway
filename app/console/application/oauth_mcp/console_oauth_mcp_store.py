"""Async SQLAlchemy ORM persistence for OAuth clients, authorization codes, and bearer tokens."""

import secrets

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.console_oauth_mcp_dto import (
    IssuedTokens,
    OAuthClientRecord,
)
from app.console.database.console_oauth_mcp_orm import (
    OAuthClientORM,
    OAuthCodeORM,
    OAuthTokenORM,
)
from app.console.exceptions.console_exceptions import OAuthGrantError
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    OAuthClientRegistrationRequest,
    OAuthClientRegistrationResponse,
)
from app.console.utils.oauth_crypto_utils import (
    normalize_scope,
    sha256_hex,
    verify_pkce,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    CONFIDENTIAL_AUTH_METHODS,
    SUPPORTED_AUTH_METHODS,
    OAuthClientAuthMethodEnum,
    OAuthGrantTypeEnum,
    OAuthMcpBudgetEnum,
    OAuthTokenKindEnum,
)

__all__ = [
    "CONFIDENTIAL_AUTH_METHODS",
    "SUPPORTED_AUTH_METHODS",
    "IssuedTokens",
    "OAuthClientAuthMethodEnum",
    "OAuthClientRecord",
    "OAuthGrantError",
    "OAuthMcpBudgetEnum",
    "OAuthTokenKindEnum",
    "access_token_is_active",
    "count_oauth_state",
    "create_authorization_code",
    "exchange_authorization_code",
    "exchange_refresh_token",
    "issue_client_credentials",
    "issue_tokens",
    "load_client",
    "register_client",
]


async def register_client(
    *,
    session: AsyncSession,
    request: OAuthClientRegistrationRequest,
) -> OAuthClientRegistrationResponse:
    """Persist a dynamically registered client.

    Args:
        session: Open async console database session.
        request: Registration request.
    Return:
        OAuthClientRegistrationResponse (with a one-time secret for confidential clients).
    """
    supported_values = {method.value for method in SUPPORTED_AUTH_METHODS}
    confidential_values = {method.value for method in CONFIDENTIAL_AUTH_METHODS}
    auth_method = (
        request.token_endpoint_auth_method
        if request.token_endpoint_auth_method in supported_values
        else OAuthClientAuthMethodEnum.NONE.value
    )
    client_id = f"hgw-{secrets.token_urlsafe(int(OAuthMcpBudgetEnum.CLIENT_ID_TOKEN_BYTES))}"
    client_secret = (
        secrets.token_urlsafe(int(OAuthMcpBudgetEnum.SECRET_TOKEN_BYTES))
        if auth_method in confidential_values
        else None
    )
    issued_at = now_epoch_ms() // 1000
    redirect_uris = [uri.strip() for uri in request.redirect_uris if uri.strip()]
    grant_types = list(request.grant_types) or [
        OAuthGrantTypeEnum.AUTHORIZATION_CODE.value,
        OAuthGrantTypeEnum.REFRESH_TOKEN.value,
    ]
    response_types = list(request.response_types) or ["code"]
    session.add(
        OAuthClientORM(
            client_id=client_id,
            client_name=request.client_name,
            redirect_uris=redirect_uris,
            grant_types=grant_types,
            response_types=response_types,
            token_endpoint_auth_method=auth_method,
            client_secret_sha256=(
                sha256_hex(value=client_secret) if client_secret is not None else None
            ),
            client_id_issued_at=issued_at,
        )
    )
    await session.commit()
    result = OAuthClientRegistrationResponse(
        client_id=client_id,
        client_secret=client_secret,
        client_name=request.client_name,
        redirect_uris=redirect_uris,
        grant_types=grant_types,
        response_types=response_types,
        token_endpoint_auth_method=auth_method,
        client_id_issued_at=issued_at,
        client_secret_expires_at=0 if client_secret is not None else None,
    )
    return result


async def load_client(*, session: AsyncSession, client_id: str) -> OAuthClientRecord | None:
    """Load a registered client.

    Args:
        session: Open async console database session.
        client_id: Client identifier.
    Return:
        OAuthClientRecord or None when unknown.
    """
    row = await session.get(OAuthClientORM, client_id)
    if row is None:
        return None
    result = OAuthClientRecord(
        client_id=client_id,
        redirect_uris=tuple(row.redirect_uris),
        secret_sha256=row.client_secret_sha256,
    )
    return result


async def create_authorization_code(
    *,
    session: AsyncSession,
    client_id: str,
    redirect_uri: str,
    scope: str,
    code_challenge: str,
    code_challenge_method: str,
) -> str:
    """Create a single-use authorization code.

    Args:
        session: Open async console database session.
        client_id: Requesting client.
        redirect_uri: Redirect URI bound to the code.
        scope: Granted scope.
        code_challenge: PKCE challenge (empty when PKCE is not used).
        code_challenge_method: S256 or plain.
    Return:
        Plaintext authorization code.
    """
    code = secrets.token_urlsafe(int(OAuthMcpBudgetEnum.AUTH_CODE_TOKEN_BYTES))
    now_ms = now_epoch_ms()
    session.add(
        OAuthCodeORM(
            code_sha256=sha256_hex(value=code),
            client_id=client_id,
            redirect_uri=redirect_uri,
            scope=scope,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            expires_at_ms=now_ms + int(OAuthMcpBudgetEnum.AUTH_CODE_TTL_MS),
            used=False,
            created_at_ms=now_ms,
        )
    )
    await session.commit()
    return code


def _stage_token(
    *,
    session: AsyncSession,
    token: str,
    kind: OAuthTokenKindEnum,
    client_id: str,
    scope: str,
    ttl_seconds: int,
) -> None:
    """Stage one hashed bearer or refresh token row into the open session.

    Args:
        session: Open async console database session.
        token: Plaintext token.
        kind: access or refresh.
        client_id: Owning client.
        scope: Granted scope.
        ttl_seconds: Lifetime.
    Return:
        None.
    """
    now_ms = now_epoch_ms()
    session.add(
        OAuthTokenORM(
            token_sha256=sha256_hex(value=token),
            token_kind=kind.value,
            client_id=client_id,
            scope=scope,
            expires_at_ms=now_ms + ttl_seconds * 1000,
            revoked=False,
            created_at_ms=now_ms,
        )
    )


async def issue_tokens(
    *,
    session: AsyncSession,
    client_id: str,
    scope: str,
    with_refresh: bool,
) -> IssuedTokens:
    """Issue and stage an access token (and optionally a refresh token) into the session.

    Args:
        session: Open async console database session.
        client_id: Owning client.
        scope: Granted scope.
        with_refresh: Whether to issue a refresh token.
    Return:
        IssuedTokens.
    """
    token_bytes = int(OAuthMcpBudgetEnum.BEARER_TOKEN_BYTES)
    access = secrets.token_urlsafe(token_bytes)
    _stage_token(
        session=session,
        token=access,
        kind=OAuthTokenKindEnum.ACCESS,
        client_id=client_id,
        scope=scope,
        ttl_seconds=int(OAuthMcpBudgetEnum.ACCESS_TOKEN_TTL_SECONDS),
    )
    refresh = secrets.token_urlsafe(token_bytes) if with_refresh else None
    if refresh is not None:
        _stage_token(
            session=session,
            token=refresh,
            kind=OAuthTokenKindEnum.REFRESH,
            client_id=client_id,
            scope=scope,
            ttl_seconds=int(OAuthMcpBudgetEnum.REFRESH_TOKEN_TTL_SECONDS),
        )
    await session.flush()
    result = IssuedTokens(access_token=access, refresh_token=refresh, scope=scope)
    return result


async def exchange_authorization_code(
    *,
    session: AsyncSession,
    code: str,
    client_id: str,
    redirect_uri: str,
    code_verifier: str,
) -> IssuedTokens:
    """Redeem a single-use authorization code (with PKCE) for tokens.

    Args:
        session: Open async console database session.
        code: Plaintext authorization code.
        client_id: Presented client id (may be empty).
        redirect_uri: Presented redirect URI (may be empty).
        code_verifier: Presented PKCE verifier.
    Return:
        IssuedTokens.
    Raises:
        OAuthGrantError: The code is unknown, used, expired or fails PKCE/binding checks.
    """
    code_hash = sha256_hex(value=code)
    row = await session.get(OAuthCodeORM, code_hash)
    if row is None or row.used or row.expires_at_ms < now_epoch_ms():
        raise OAuthGrantError("invalid_grant", "authorization code is invalid or expired")
    client_mismatch = bool(client_id) and client_id != row.client_id
    redirect_mismatch = bool(redirect_uri) and redirect_uri != row.redirect_uri
    if client_mismatch or redirect_mismatch:
        raise OAuthGrantError("invalid_grant", "client_id or redirect_uri mismatch")
    if row.code_challenge and not verify_pkce(
        code_challenge=row.code_challenge,
        method=row.code_challenge_method,
        verifier=code_verifier,
    ):
        raise OAuthGrantError("invalid_grant", "PKCE code_verifier verification failed")
    row.used = True
    result = await issue_tokens(
        session=session,
        client_id=row.client_id,
        scope=row.scope,
        with_refresh=True,
    )
    await session.commit()
    return result


async def exchange_refresh_token(
    *,
    session: AsyncSession,
    refresh_token: str,
    client_id: str,
) -> IssuedTokens:
    """Rotate a refresh token into a new access/refresh token pair.

    Args:
        session: Open async console database session.
        refresh_token: Presented refresh token.
        client_id: Presented client id (may be empty).
    Return:
        IssuedTokens.
    Raises:
        OAuthGrantError: The refresh token is unknown, revoked, expired or foreign.
    """
    refresh_hash = sha256_hex(value=refresh_token)
    stmt = select(OAuthTokenORM).where(
        OAuthTokenORM.token_sha256 == refresh_hash,
        OAuthTokenORM.token_kind == OAuthTokenKindEnum.REFRESH.value,
    )
    row = await session.scalar(stmt)
    invalid = (
        row is None
        or row.revoked
        or row.expires_at_ms < now_epoch_ms()
        or (bool(client_id) and client_id != row.client_id)
    )
    if invalid or row is None:
        raise OAuthGrantError("invalid_grant", "refresh token is invalid or expired")
    row.revoked = True
    result = await issue_tokens(
        session=session,
        client_id=row.client_id,
        scope=row.scope,
        with_refresh=True,
    )
    await session.commit()
    return result


async def issue_client_credentials(
    *,
    session: AsyncSession,
    client: OAuthClientRecord,
    scope: str,
) -> IssuedTokens:
    """Issue an access token for the client_credentials grant.

    Args:
        session: Open async console database session.
        client: Authenticated client.
        scope: Requested scope.
    Return:
        IssuedTokens without a refresh token.
    """
    result = await issue_tokens(
        session=session,
        client_id=client.client_id,
        scope=normalize_scope(raw=scope),
        with_refresh=False,
    )
    await session.commit()
    return result


async def access_token_is_active(*, session: AsyncSession, token: str) -> bool:
    """Check whether a presented bearer access token is valid.

    Args:
        session: Open async console database session.
        token: Presented access token.
    Return:
        True when the token exists, is unrevoked and unexpired.
    """
    stmt = select(OAuthTokenORM.token_sha256).where(
        OAuthTokenORM.token_sha256 == sha256_hex(value=token),
        OAuthTokenORM.token_kind == OAuthTokenKindEnum.ACCESS.value,
        OAuthTokenORM.revoked.is_(False),
        OAuthTokenORM.expires_at_ms >= now_epoch_ms(),
    )
    existing = await session.scalar(stmt)
    result = existing is not None
    return result


async def count_oauth_state(*, session: AsyncSession) -> tuple[int, int]:
    """Count registered clients and active access tokens.

    Args:
        session: Open async console database session.
    Return:
        Tuple of (registered clients, active access tokens).
    """
    clients_count = await session.scalar(select(func.count()).select_from(OAuthClientORM))
    tokens_count = await session.scalar(
        select(func.count())
        .select_from(OAuthTokenORM)
        .where(
            OAuthTokenORM.token_kind == OAuthTokenKindEnum.ACCESS.value,
            OAuthTokenORM.revoked.is_(False),
            OAuthTokenORM.expires_at_ms >= now_epoch_ms(),
        )
    )
    result = (clients_count or 0, tokens_count or 0)
    return result
