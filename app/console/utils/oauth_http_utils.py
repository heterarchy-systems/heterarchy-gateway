"""HTTP boundary request extractors and StreamingResponse/JSON-RPC builders for OAuth / MCP."""

import base64
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from fastapi import Request, Response, status
from fastapi.responses import StreamingResponse

from app.console.application.inner_dto.console_oauth_mcp_dto import (
    McpHttpRequestContext,
    McpInfoOutcome,
    McpRpcOutcome,
    OAuthAuthorizeResult,
    OAuthTokenRequestContext,
    OAuthTokenResult,
)
from app.console.application.inner_dto.types.console_wire_types import (
    OAuthAuthorizedReceiptWireDict,
    OAuthErrorWireDict,
)
from app.console.exceptions.console_exceptions import (
    OAuthGrantError,
    console_too_many_requests_error,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    MCP_PROTOCOL_VERSION,
    MCP_SERVER_NAME,
    MCP_SERVER_VERSION,
    MCP_SUPPORTED_PROTOCOL_VERSIONS,
    McpEndpointInfoResponse,
    McpInitializeResult,
    McpJsonRpcError,
    McpJsonRpcResponse,
    McpPingResult,
    McpServerCapabilities,
    McpServerInfo,
    McpToolCallResult,
    McpToolsCapability,
    McpToolsListResult,
    OAuthTokenResponse,
)
from app.console.utils.cli_utils import (
    is_direct_local_request,
    is_loopback_peer_request,
)
from app.console.utils.json_field_utils import (
    as_json_object,
    optional_non_empty_str,
    optional_strict_int_or_str,
)
from app.console.utils.oauth_crypto_utils import sha256_hex
from app.console.utils.runtime_settings_utils import (
    cached_public_domain,
    load_env_public_origin,
)
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    McpJsonRpcErrorCodeEnum,
    OAuthRateLimitBudgetEnum,
    OAuthRedisKeyEnum,
)
from app.shared.redis.redis_coordination import RedisCoordinationStore
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import decode_json, encode_json, validate_json_object

AUTH_SCHEME = "Bearer"
JSONRPC_VERSION = "2.0"
NO_STORE_HEADERS: dict[str, str] = {"Cache-Control": "no-store", "Pragma": "no-cache"}
MCP_INSTRUCTIONS = (
    "Heterarchy Gateway MCP: inspect, provision, and schedule autonomous organization workflows. "
    "Use heterarchy_status for a live overview, heterarchy_list_installed_skills for installed "
    "persona-* and domain skills, heterarchy_list_agent_profiles / heterarchy_create_agent_profile "
    "/ heterarchy_update_agent_profile to manage global Agent Profiles with personaSkillId, "
    "heterarchy_create_organization / heterarchy_create_organization_team / "
    "heterarchy_add_organization_team_member to build Native Organizations and Teams, "
    "heterarchy_list_teams / heterarchy_list_elections for team governance, "
    "heterarchy_list_schedules / heterarchy_create_schedule / heterarchy_update_schedule / "
    "heterarchy_delete_schedule / heterarchy_run_schedule_now to schedule recurring team "
    "discussions, CLI check-ins, and autonomous DAG runs (differential autonomy gate auto-approves "
    "routine meetings and >=60m DAGs while escalating full-access or <60m write DAGs to CEO "
    "approval), heterarchy_list_skill_packages for Skill Packages, and heterarchy_broker_status "
    "for Broker connectivity."
)


def first_header(*, request: Request, name: str) -> str:
    """Read the first comma-separated value of a request header.

    Args:
        request: Current request.
        name: Header name.
    Return:
        Trimmed first value or an empty string.
    """
    result = request.headers.get(name, "").split(",")[0].strip()
    return result


def _sanitized_origin_scheme(*, raw: str) -> str | None:
    """Accept only ``http`` or ``https`` schemes from request or proxy headers.

    Args:
        raw: Candidate scheme value.
    Return:
        Lowercase ``http`` or ``https``, or None when invalid.
    """
    cleaned = raw.strip().lower()
    result = cleaned if cleaned in {"http", "https"} else None
    return result


def _sanitized_origin_host(*, raw: str) -> str | None:
    """Validate one host[:port] value safe for origin and WWW-Authenticate header reflection.

    Args:
        raw: Candidate Host or X-Forwarded-Host value.
    Return:
        Clean host[:port] string without quotes, whitespace, control chars, or paths, else None.
    """
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 255:
        return None
    if any(
        ord(ch) <= 32 or ord(ch) == 127 or ch in {'"', "'", "\\", "@", "/", "?", "#"}
        for ch in cleaned
    ):
        return None
    parts = urlsplit(f"//{cleaned}")
    if (
        not parts.hostname
        or parts.path
        or parts.query
        or parts.fragment
        or parts.username is not None
        or parts.password is not None
        or parts.netloc.endswith(":")
    ):
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    if port is not None and not 1 <= port <= 65535:
        return None
    return cleaned


def _rightmost_header(*, request: Request, name: str) -> str:
    """Read the rightmost non-empty comma-separated value of a request header.

    Args:
        request: Current request.
        name: Header name.
    Return:
        Trimmed rightmost value or an empty string.
    """
    parts = [
        segment.strip() for segment in request.headers.get(name, "").split(",") if segment.strip()
    ]
    result = parts[-1] if parts else ""
    return result


def resolve_public_origin(*, request: Request) -> str:
    """Resolve the externally visible origin, sanitizing proxy headers from trusted loopback peers.

    Args:
        request: Current request.
    Return:
        Origin without a trailing slash.
    """
    trust_proxy = is_loopback_peer_request(request=request)
    forwarded_proto = (
        _sanitized_origin_scheme(raw=first_header(request=request, name="x-forwarded-proto"))
        if trust_proxy
        else None
    )
    proto = forwarded_proto or _sanitized_origin_scheme(raw=request.url.scheme) or "http"
    forwarded_host = (
        _sanitized_origin_host(raw=first_header(request=request, name="x-forwarded-host"))
        if trust_proxy
        else None
    )
    direct_host = _sanitized_origin_host(raw=first_header(request=request, name="host"))
    host = forwarded_host or direct_host
    if host:
        resolved = f"{proto}://{host}"
        return resolved
    result = str(request.base_url).rstrip("/")
    return result


def resolve_effective_mcp_origin(
    *,
    request: Request,
    configured_public_domain: str | None = None,
) -> str:
    """Resolve the effective origin for OAuth 2.0 discovery and remote MCP endpoints.

    Args:
        request: Current request.
        configured_public_domain: Explicit HTTPS public domain from DB or environment, if set.
    Return:
        Configured HTTPS public domain, GATEWAY_PUBLIC_ORIGIN fallback, or request public origin.
    """
    if configured_public_domain:
        return configured_public_domain
    env_origin = load_env_public_origin()
    if env_origin is not None:
        return env_origin
    result = resolve_public_origin(request=request)
    return result


def json_stream_response(
    *,
    payload: OAuthAuthorizedReceiptWireDict | OAuthErrorWireDict,
    status_code: int,
    headers: dict[str, str] | None = None,
) -> StreamingResponse:
    """Build a small JSON body response for spec-mandated non-model payloads.

    Args:
        payload: JSON object to send.
        status_code: HTTP status code.
        headers: Optional extra headers.
    Return:
        StreamingResponse carrying the JSON body.
    """
    body = encode_json(value=validate_json_object(value=payload))
    result = StreamingResponse(
        iter([body]),
        status_code=status_code,
        media_type="application/json",
        headers=headers,
    )
    return result


def redirect_with_params(*, redirect_uri: str, params: dict[str, str]) -> str:
    """Append query parameters to a redirect URI.

    Args:
        redirect_uri: Registered redirect URI.
        params: Parameters to append (empty values are dropped).
    Return:
        Redirect URL.
    """
    query = urlencode({key: value for key, value in params.items() if value})
    separator = "&" if "?" in redirect_uri else "?"
    result = f"{redirect_uri}{separator}{query}"
    return result


def extract_client_credentials(*, request: Request, params: dict[str, str]) -> tuple[str, str]:
    """Extract client credentials from HTTP Basic auth or token parameters.

    Args:
        request: Token request.
        params: Parsed token parameters.
    Return:
        Tuple of (client_id, client_secret); either may be empty.
    """
    scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "basic" and encoded.strip():
        try:
            decoded = base64.b64decode(encoded.strip()).decode("utf-8")
        except ValueError:
            decoded = ""
        basic_id, _, basic_secret = decoded.partition(":")
        if basic_id:
            return (unquote(basic_id), unquote(basic_secret))
    result = (params.get("client_id", ""), params.get("client_secret", ""))
    return result


async def extract_token_request_context(*, request: Request) -> OAuthTokenRequestContext:
    """Parse form-urlencoded or JSON token inputs and Basic credentials at the HTTP boundary.

    Args:
        request: Incoming FastAPI token request.
    Return:
        Immutable OAuthTokenRequestContext for the application layer.
    """
    body = await request.body()
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" not in content_type:
        form_params = dict(
            parse_qsl(body.decode("utf-8", errors="replace"), keep_blank_values=True)
        )
        client_id, client_secret = extract_client_credentials(request=request, params=form_params)
        return OAuthTokenRequestContext(
            params=form_params,
            client_id=client_id,
            client_secret=client_secret,
            malformed_error=None,
        )
    try:
        decoded = decode_json(payload=body)
    except ValueError:
        return OAuthTokenRequestContext(
            params={},
            client_id="",
            client_secret="",
            malformed_error=OAuthGrantError("invalid_request", "malformed JSON body"),
        )
    obj = as_json_object(value=decoded)
    if obj is None:
        return OAuthTokenRequestContext(
            params={},
            client_id="",
            client_secret="",
            malformed_error=OAuthGrantError(
                "invalid_request", "token request body must be a JSON object"
            ),
        )
    json_params: dict[str, str] = {}
    for key, raw_value in obj.items():
        scalar = optional_strict_int_or_str(value=raw_value)
        if scalar is not None:
            json_params[key] = str(scalar)
    client_id, client_secret = extract_client_credentials(request=request, params=json_params)
    result = OAuthTokenRequestContext(
        params=json_params,
        client_id=client_id,
        client_secret=client_secret,
        malformed_error=None,
    )
    return result


def build_mcp_info_context(
    *,
    request: Request,
    configured_public_domain: str | None = None,
) -> McpHttpRequestContext:
    """Extract transport metadata for GET /mcp without reading a body.

    Args:
        request: Incoming FastAPI GET /mcp request.
        configured_public_domain: Authoritative HTTPS public domain loaded from DB, if any.
    Return:
        Immutable McpHttpRequestContext.
    """
    proxied = not is_direct_local_request(request=request)
    effective_domain = (
        configured_public_domain if configured_public_domain is not None else cached_public_domain()
    )
    result = McpHttpRequestContext(
        origin=resolve_effective_mcp_origin(
            request=request,
            configured_public_domain=effective_domain,
        ),
        authorization=request.headers.get("authorization", ""),
        accept=request.headers.get("accept", ""),
        is_proxied=proxied,
        raw_body=b"",
    )
    return result


async def read_mcp_request_context(
    *,
    request: Request,
    configured_public_domain: str | None = None,
) -> McpHttpRequestContext:
    """Extract transport metadata and raw body bytes for POST /mcp.

    Args:
        request: Incoming FastAPI POST /mcp request.
        configured_public_domain: Authoritative HTTPS public domain loaded from DB, if any.
    Return:
        Immutable McpHttpRequestContext.
    """
    base = build_mcp_info_context(
        request=request,
        configured_public_domain=configured_public_domain,
    )
    raw_body = await request.body()
    result = McpHttpRequestContext(
        origin=base.origin,
        authorization=base.authorization,
        accept=base.accept,
        is_proxied=base.is_proxied,
        raw_body=raw_body,
    )
    return result


def build_authorize_http_response(*, outcome: OAuthAuthorizeResult) -> StreamingResponse:
    """Translate OAuthAuthorizeResult into a 302 redirect or 200 JSON receipt.

    Args:
        outcome: Authorization workflow result.
    Return:
        StreamingResponse carrying redirect headers or JSON receipt.
    """
    if outcome.redirect_location is not None:
        redirect = StreamingResponse(
            iter([b""]),
            status_code=status.HTTP_302_FOUND,
            headers={"Location": outcome.redirect_location},
        )
        return redirect
    result = json_stream_response(
        payload=OAuthAuthorizedReceiptWireDict(
            status="authorized",
            code=outcome.code,
            state=outcome.state,
            message="Heterarchy Gateway authorized this client; exchange the code at /oauth/token.",
        ),
        status_code=status.HTTP_200_OK,
    )
    return result


def build_token_http_response(
    *,
    outcome: OAuthTokenResult,
    response: Response,
) -> OAuthTokenResponse | StreamingResponse:
    """Translate OAuthTokenResult into a typed OAuthTokenResponse or RFC 6749 error stream.

    Args:
        outcome: Token exchange result.
        response: FastAPI response receiving Cache-Control headers.
    Return:
        OAuthTokenResponse or error StreamingResponse.
    """
    if outcome.tokens is not None:
        response.headers.update(NO_STORE_HEADERS)
        return outcome.tokens
    result = json_stream_response(
        payload=OAuthErrorWireDict(
            error=outcome.error_code or "invalid_request",
            error_description=outcome.error_description or "token exchange failed",
        ),
        status_code=outcome.status_code,
        headers=NO_STORE_HEADERS,
    )
    return result


def build_mcp_info_http_response(
    *,
    outcome: McpInfoOutcome,
) -> McpEndpointInfoResponse | StreamingResponse:
    """Translate McpInfoOutcome into McpEndpointInfoResponse or 405 StreamingResponse.

    Args:
        outcome: MCP endpoint info outcome.
    Return:
        McpEndpointInfoResponse or 405 StreamingResponse.
    """
    if outcome.reject_sse or outcome.info is None:
        rejected = StreamingResponse(
            iter([b""]),
            status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
            headers={"Allow": "POST"},
        )
        return rejected
    return outcome.info


def build_mcp_rpc_http_response(
    *,
    outcome: McpRpcOutcome,
) -> McpJsonRpcResponse | StreamingResponse:
    """Translate McpRpcOutcome into McpJsonRpcResponse or 202 notification StreamingResponse.

    Args:
        outcome: MCP JSON-RPC dispatch outcome.
    Return:
        McpJsonRpcResponse or 202 StreamingResponse.
    """
    if outcome.accepted_notification or outcome.response is None:
        accepted = StreamingResponse(iter([b""]), status_code=status.HTTP_202_ACCEPTED)
        return accepted
    return outcome.response


def rpc_error_response(
    *,
    request_id: int | str | None,
    code: McpJsonRpcErrorCodeEnum,
    message: str,
) -> McpJsonRpcResponse:
    """Build a JSON-RPC error response.

    Args:
        request_id: Request id.
        code: JSON-RPC error code enum.
        message: Error message.
    Return:
        McpJsonRpcResponse.
    """
    result = McpJsonRpcResponse(
        jsonrpc=JSONRPC_VERSION,
        id=request_id,
        result=None,
        error=McpJsonRpcError(code=int(code), message=message),
    )
    return result


def rpc_result_response(
    *,
    request_id: int | str | None,
    result_payload: McpInitializeResult | McpToolsListResult | McpToolCallResult | McpPingResult,
) -> McpJsonRpcResponse:
    """Build a JSON-RPC success response.

    Args:
        request_id: Request id.
        result_payload: Method result.
    Return:
        McpJsonRpcResponse.
    """
    result = McpJsonRpcResponse(
        jsonrpc=JSONRPC_VERSION,
        id=request_id,
        result=result_payload,
        error=None,
    )
    return result


def build_initialize_result(*, params: dict[str, JsonValue]) -> McpInitializeResult:
    """Negotiate the protocol version and describe the server.

    Args:
        params: initialize params.
    Return:
        McpInitializeResult.
    """
    requested = optional_non_empty_str(value=params.get("protocolVersion"))
    version = (
        requested
        if requested is not None and requested in MCP_SUPPORTED_PROTOCOL_VERSIONS
        else MCP_PROTOCOL_VERSION
    )
    result = McpInitializeResult(
        protocol_version=version,
        capabilities=McpServerCapabilities(tools=McpToolsCapability(list_changed=False)),
        server_info=McpServerInfo(name=MCP_SERVER_NAME, version=MCP_SERVER_VERSION),
        instructions=MCP_INSTRUCTIONS,
    )
    return result


def resolve_rate_limit_subject(
    *,
    request: Request,
    prefer_bearer_subject: bool,
) -> str:
    """Derive a bounded, hashed rate-limit subject identifier from bearer token or client IP.

    Args:
        request: Incoming FastAPI request.
        prefer_bearer_subject: When True, key by presented bearer token digest before client IP.
    Return:
        Safe fixed-length rate-limit subject tag (``bearer:<hex>`` or ``ip:<hex>``).
    """
    digest_len = int(OAuthRateLimitBudgetEnum.SUBJECT_DIGEST_HEX_LENGTH)
    if prefer_bearer_subject:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        presented = token.strip() if scheme.lower() == "bearer" else ""
        if presented:
            bearer_subject = f"bearer:{sha256_hex(value=presented)[:digest_len]}"
            return bearer_subject
    trust_proxy = is_loopback_peer_request(request=request)
    if trust_proxy:
        raw_ip = (
            _rightmost_header(request=request, name="x-forwarded-for")
            or first_header(request=request, name="x-real-ip")
            or (request.client.host if request.client is not None and request.client.host else "")
            or "unknown"
        )
    else:
        raw_ip = (
            request.client.host if request.client is not None and request.client.host else ""
        ) or "unknown"
    normalized_ip = raw_ip.strip().lower() or "unknown"
    ip_subject = f"ip:{sha256_hex(value=normalized_ip)[:digest_len]}"
    return ip_subject


async def enforce_public_rate_limit(
    *,
    request: Request,
    coordination_store: RedisCoordinationStore | None,
    key_prefix: OAuthRedisKeyEnum,
    limit: int,
    window_seconds: int,
    prefer_bearer_subject: bool = False,
) -> None:
    """Enforce fail-open fixed-window Redis rate limiting for a public OAuth/MCP endpoint.

    Args:
        request: Incoming FastAPI request.
        coordination_store: Optional shared Redis coordination store.
        key_prefix: Logical bucket prefix identifying the protected endpoint.
        limit: Maximum requests permitted within ``window_seconds``.
        window_seconds: Fixed-window duration in seconds.
        prefer_bearer_subject: When True, partition by bearer token digest if presented.
    Return:
        None when the request is admitted.
    Raises:
        HTTPException: 429 Too Many Requests carrying a ``Retry-After`` header when rejected.
    """
    if coordination_store is None:
        return
    subject = resolve_rate_limit_subject(
        request=request,
        prefer_bearer_subject=prefer_bearer_subject,
    )
    decision = await coordination_store.check_rate_limit(
        key=f"{key_prefix.value}{subject}",
        limit=limit,
        window_seconds=window_seconds,
        fail_open=True,
    )
    if not decision.allowed:
        raise console_too_many_requests_error(
            message="Rate limit exceeded; retry after the advertised delay.",
            retry_after_seconds=decision.retry_after_seconds,
        )
