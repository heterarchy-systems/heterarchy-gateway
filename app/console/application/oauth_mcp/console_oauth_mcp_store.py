"""PostgreSQL ORM persistence for OAuth clients/tokens and Redis GETDEL PKCE authorization codes."""

import secrets
from typing import Annotated

from pydantic import Field, ValidationError
from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.console_oauth_mcp_dto import (
    IssuedTokens,
    OAuthClientRecord,
)
from app.console.database.console_oauth_mcp_orm import (
    OAuthClientORM,
    OAuthTokenORM,
)
from app.console.exceptions.console_exceptions import (
    OAuthGrantError,
    console_bad_request_error,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    OAuthClientRegistrationRequest,
    OAuthClientRegistrationResponse,
)
from app.console.utils.oauth_crypto_utils import (
    is_valid_oauth_redirect_uri,
    normalize_scope,
    sha256_hex,
    verify_client_secret,
    verify_pkce,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    CONFIDENTIAL_AUTH_METHODS,
    SUPPORTED_AUTH_METHODS,
    OAuthClientAuthMethodEnum,
    OAuthGrantTypeEnum,
    OAuthMcpBudgetEnum,
    OAuthRedisKeyEnum,
    OAuthTokenKindEnum,
)
from app.shared.redis.redis_coordination import RedisCoordinationStore
from app.shared.redis.resp_wire import RedisRespError


class _RedisOAuthPkceRecord(StrictSchemaModel):
    """Typed ephemeral OAuth 2.0 PKCE authorization code record stored in Redis."""

    client_id: Annotated[str, Field(description="OAuth client identifier bound to the code.")]
    redirect_uri: Annotated[str, Field(description="Redirect URI bound to the code.")]
    scope: Annotated[str, Field(description="Granted space-delimited OAuth scopes.")]
    code_challenge: Annotated[
        str, Field(description="PKCE code challenge string (empty when PKCE is omitted).")
    ]
    code_challenge_method: Annotated[
        str, Field(description="PKCE challenge method such as S256 or plain.")
    ]
    expires_at_ms: Annotated[int, Field(description="Expiration time in Unix milliseconds.", ge=0)]
    created_at_ms: Annotated[int, Field(description="Creation time in Unix milliseconds.", ge=0)]


def _require_active_coordination(
    *,
    coordination_store: RedisCoordinationStore | None,
) -> RedisCoordinationStore:
    """Require an active Redis coordination store for single-use OAuth PKCE codes.

    Args:
        coordination_store: Optional shared RedisCoordinationStore.
    Return:
        Active RedisCoordinationStore bound to an enabled Redis pool.
    Raises:
        RedisRespError: Redis coordination is missing or disabled.
    """
    if coordination_store is None or not coordination_store.pool.config.enabled:
        raise RedisRespError("OAuth PKCE Redis coordination store is unavailable")
    return coordination_store


def _verify_pkce_binding(
    *,
    expected_client_id: str,
    expected_redirect_uri: str,
    code_challenge: str,
    code_challenge_method: str,
    presented_client_id: str,
    presented_redirect_uri: str,
    code_verifier: str,
) -> None:
    """Validate client binding, redirect URI binding, and PKCE verifier against stored metadata.

    Args:
        expected_client_id: Client identifier recorded when the code was minted.
        expected_redirect_uri: Redirect URI recorded when the code was minted.
        code_challenge: Stored PKCE challenge (empty when PKCE was not used).
        code_challenge_method: Stored PKCE verification method.
        presented_client_id: Presented client_id from the token request.
        presented_redirect_uri: Presented redirect_uri from the token request.
        code_verifier: Presented PKCE code_verifier from the token request.
    Return:
        None when all bindings match.
    Raises:
        OAuthGrantError: Binding mismatch or failed PKCE verification.
    """
    client_mismatch = bool(expected_client_id) and presented_client_id != expected_client_id
    redirect_mismatch = bool(expected_redirect_uri) and (
        presented_redirect_uri != expected_redirect_uri
    )
    if client_mismatch or redirect_mismatch:
        raise OAuthGrantError(
            error="invalid_grant",
            description="client_id or redirect_uri mismatch",
        )
    if code_challenge and not verify_pkce(
        code_challenge=code_challenge,
        method=code_challenge_method,
        verifier=code_verifier,
    ):
        raise OAuthGrantError(
            error="invalid_grant",
            description="PKCE code_verifier verification failed",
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
    for candidate_uri in redirect_uris:
        if not is_valid_oauth_redirect_uri(uri=candidate_uri):
            raise console_bad_request_error(
                message="redirect_uris must contain valid HTTPS or loopback HTTP URIs without fragments"
            )
    supported_grants = {grant.value for grant in OAuthGrantTypeEnum}
    requested_grants = list(request.grant_types) or [
        OAuthGrantTypeEnum.AUTHORIZATION_CODE.value,
        OAuthGrantTypeEnum.REFRESH_TOKEN.value,
    ]
    grant_types = list(dict.fromkeys(requested_grants))
    if any(grant not in supported_grants for grant in grant_types):
        raise console_bad_request_error(message="grant_types contains an unsupported grant type")
    if (
        OAuthGrantTypeEnum.CLIENT_CREDENTIALS.value in grant_types
        and auth_method not in confidential_values
    ):
        raise console_bad_request_error(
            message="client_credentials grant requires confidential client authentication"
        )
    response_types = list(request.response_types) or ["code"]
    stale_cutoff = issued_at - int(OAuthMcpBudgetEnum.STALE_CLIENT_TTL_SECONDS)
    active_token_exists = exists(
        select(1).where(
            OAuthTokenORM.client_id == OAuthClientORM.client_id,
            OAuthTokenORM.revoked.is_(False),
        )
    )
    await session.execute(
        delete(OAuthClientORM).where(
            OAuthClientORM.client_id_issued_at < stale_cutoff,
            ~active_token_exists,
        )
    )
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
        grant_types=tuple(row.grant_types),
        secret_sha256=row.client_secret_sha256,
    )
    return result


async def create_authorization_code(
    *,
    client_id: str,
    redirect_uri: str,
    scope: str,
    code_challenge: str,
    code_challenge_method: str,
    coordination_store: RedisCoordinationStore | None = None,
) -> str:
    """Create a single-use PKCE authorization code stored exclusively in Redis.

    Args:
        client_id: Requesting client.
        redirect_uri: Redirect URI bound to the code.
        scope: Granted scope.
        code_challenge: PKCE challenge (empty when PKCE is not used).
        code_challenge_method: S256 or plain.
        coordination_store: Shared Redis coordination store for ephemeral GETDEL codes.
    Return:
        Plaintext authorization code.
    Raises:
        RedisRespError: Redis coordination is unavailable or rejected storage.
    """
    active_store = _require_active_coordination(coordination_store=coordination_store)
    code = secrets.token_urlsafe(int(OAuthMcpBudgetEnum.AUTH_CODE_TOKEN_BYTES))
    code_hash = sha256_hex(value=code)
    now_ms = now_epoch_ms()
    expires_at_ms = now_ms + int(OAuthMcpBudgetEnum.AUTH_CODE_TTL_MS)
    record = _RedisOAuthPkceRecord(
        client_id=client_id,
        redirect_uri=redirect_uri,
        scope=scope,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        expires_at_ms=expires_at_ms,
        created_at_ms=now_ms,
    )
    stored = await active_store.store_ephemeral_secret(
        key=f"{OAuthRedisKeyEnum.PKCE_CODE_PREFIX.value}{code_hash}",
        value=record.model_dump_json(),
        ttl_seconds=int(OAuthMcpBudgetEnum.AUTH_CODE_TTL_SECONDS),
        fail_open=False,
    )
    if not stored:
        raise RedisRespError("Redis rejected OAuth PKCE authorization code storage")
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


async def _prune_inactive_tokens(*, session: AsyncSession, now_ms: int) -> None:
    """Delete expired or revoked OAuth token rows so oauth_tokens does not grow unbounded.

    Args:
        session: Open async console database session.
        now_ms: Current Unix epoch timestamp in milliseconds.
    Return:
        None.
    """
    await session.execute(
        delete(OAuthTokenORM)
        .where(
            or_(
                OAuthTokenORM.revoked.is_(True),
                OAuthTokenORM.expires_at_ms < now_ms,
            )
        )
        .execution_options(synchronize_session="fetch")
    )


async def issue_tokens(
    *,
    session: AsyncSession,
    client_id: str,
    scope: str,
    with_refresh: bool,
) -> IssuedTokens:
    """Prune stale tokens, then issue and stage an access token (and optional refresh token).

    Args:
        session: Open async console database session.
        client_id: Owning client.
        scope: Granted scope.
        with_refresh: Whether to issue a refresh token.
    Return:
        IssuedTokens.
    """
    await _prune_inactive_tokens(session=session, now_ms=now_epoch_ms())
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


async def _consume_pkce_record_redis(
    *,
    coordination_store: RedisCoordinationStore,
    code_hash: str,
) -> _RedisOAuthPkceRecord:
    """Atomically fetch and delete one PKCE authorization code record from Redis via GETDEL.

    Args:
        coordination_store: Active Redis coordination store.
        code_hash: SHA-256 hex digest of the presented authorization code.
    Return:
        Validated _RedisOAuthPkceRecord.
    Raises:
        OAuthGrantError: Missing, corrupt, expired, or already consumed authorization code.
    """
    raw_record = await coordination_store.consume_once_getdel(
        key=f"{OAuthRedisKeyEnum.PKCE_CODE_PREFIX.value}{code_hash}",
        fail_open=False,
    )
    if raw_record is None:
        raise OAuthGrantError(
            error="invalid_grant",
            description="authorization code is invalid or expired",
        )
    try:
        record = _RedisOAuthPkceRecord.model_validate_json(raw_record)
    except ValidationError as error:
        raise OAuthGrantError(
            error="invalid_grant",
            description="authorization code is invalid or expired",
        ) from error
    if record.expires_at_ms < now_epoch_ms():
        raise OAuthGrantError(
            error="invalid_grant",
            description="authorization code is invalid or expired",
        )
    return record


async def exchange_authorization_code(
    *,
    session: AsyncSession,
    code: str,
    client_id: str,
    client_secret: str = "",
    redirect_uri: str,
    code_verifier: str,
    coordination_store: RedisCoordinationStore | None = None,
) -> IssuedTokens:
    """Redeem a single-use Redis-backed authorization code (with PKCE) for bearer tokens.

    Args:
        session: Open async console database session.
        code: Plaintext authorization code.
        client_id: Presented client id (required when bound on the code).
        client_secret: Presented client secret (verified when the bound client is confidential).
        redirect_uri: Presented redirect URI (required when bound on the code).
        code_verifier: Presented PKCE verifier.
        coordination_store: Shared Redis coordination store for atomic GETDEL consumption.
    Return:
        IssuedTokens.
    Raises:
        OAuthGrantError: The code is unknown, used, expired or fails PKCE/binding checks.
        RedisRespError: Redis coordination is unavailable.
    """
    active_store = _require_active_coordination(coordination_store=coordination_store)
    code_hash = sha256_hex(value=code)
    record = await _consume_pkce_record_redis(
        coordination_store=active_store,
        code_hash=code_hash,
    )
    if record.client_id:
        bound_client = await load_client(session=session, client_id=record.client_id)
        if bound_client is not None:
            if OAuthGrantTypeEnum.AUTHORIZATION_CODE.value not in bound_client.grant_types:
                raise OAuthGrantError(
                    error="unauthorized_client",
                    description="client is not allowed authorization_code",
                )
            if bound_client.secret_sha256 is not None:
                if client_id != bound_client.client_id:
                    raise OAuthGrantError(
                        error="invalid_client",
                        description="client authentication failed",
                    )
                verify_client_secret(client=bound_client, presented=client_secret)
    _verify_pkce_binding(
        expected_client_id=record.client_id,
        expected_redirect_uri=record.redirect_uri,
        code_challenge=record.code_challenge,
        code_challenge_method=record.code_challenge_method,
        presented_client_id=client_id,
        presented_redirect_uri=redirect_uri,
        code_verifier=code_verifier,
    )
    result = await issue_tokens(
        session=session,
        client_id=record.client_id,
        scope=record.scope,
        with_refresh=True,
    )
    await session.commit()
    return result


async def exchange_refresh_token(
    *,
    session: AsyncSession,
    refresh_token: str,
    client_id: str,
    client_secret: str = "",
) -> IssuedTokens:
    """Atomically rotate a refresh token into a new access/refresh token pair.

    Args:
        session: Open async console database session.
        refresh_token: Presented refresh token.
        client_id: Presented client id (required for confidential clients).
        client_secret: Presented client secret (verified for confidential clients).
    Return:
        IssuedTokens.
    Raises:
        OAuthGrantError: The refresh token is unknown, revoked, expired or foreign.
    """
    refresh_hash = sha256_hex(value=refresh_token)
    stmt = (
        select(OAuthTokenORM)
        .where(
            OAuthTokenORM.token_sha256 == refresh_hash,
            OAuthTokenORM.token_kind == OAuthTokenKindEnum.REFRESH.value,
        )
        .with_for_update()
    )
    row = await session.scalar(stmt)
    if row is None or row.revoked or row.expires_at_ms < now_epoch_ms():
        raise OAuthGrantError(
            error="invalid_grant",
            description="refresh token is invalid or expired",
        )
    bound_client = (
        await load_client(session=session, client_id=row.client_id) if row.client_id else None
    )
    if bound_client is not None:
        if OAuthGrantTypeEnum.REFRESH_TOKEN.value not in bound_client.grant_types:
            raise OAuthGrantError(
                error="unauthorized_client",
                description="client is not allowed refresh_token",
            )
        if bound_client.secret_sha256 is not None:
            if client_id != bound_client.client_id:
                raise OAuthGrantError(
                    error="invalid_client",
                    description="client authentication failed",
                )
            verify_client_secret(client=bound_client, presented=client_secret)
    if bool(client_id) and client_id != row.client_id:
        raise OAuthGrantError(
            error="invalid_grant",
            description="refresh token is invalid or expired",
        )
    row.revoked = True
    await session.flush()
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
