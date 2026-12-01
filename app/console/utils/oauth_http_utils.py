"""HTTP boundary request extractors and StreamingResponse/JSON-RPC builders for OAuth / MCP."""

import base64
from urllib.parse import parse_qsl, unquote, urlencode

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
from app.console.exceptions.console_exceptions import OAuthGrantError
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
from app.console.utils.json_field_utils import (
    as_json_object,
    optional_non_empty_str,
    optional_strict_int_or_str,
)
from app.console.utils.runtime_settings_utils import (
    cached_public_domain,
    load_env_public_origin,
)
from app.shared.ingredient_element.gateway.oauth_mcp_enums import McpJsonRpcErrorCodeEnum
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import decode_json, encode_json, validate_json_object

AUTH_SCHEME = "Bearer"
JSONRPC_VERSION = "2.0"
NO_STORE_HEADERS: dict[str, str] = {"Cache-Control": "no-store", "Pragma": "no-cache"}
MCP_INSTRUCTIONS = (
    "Heterarchy Gateway MCP: read live Heterarchy organization state. Use heterarchy_status "
    "for an overview, heterarchy_list_teams / heterarchy_list_elections for governance, "
    "heterarchy_list_skill_packages / heterarchy_list_schedules for automation and "
    "heterarchy_broker_status for Broker connectivity."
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


def resolve_public_origin(*, request: Request) -> str:
    """Resolve the externally visible origin, honoring reverse-proxy headers.

    Args:
        request: Current request.
    Return:
        Origin without a trailing slash.
    """
    proto = first_header(request=request, name="x-forwarded-proto") or request.url.scheme
    host = first_header(request=request, name="x-forwarded-host") or first_header(
        request=request, name="host"
    )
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
    proxied = bool(
        first_header(request=request, name="x-forwarded-host")
        or first_header(request=request, name="x-forwarded-for")
    )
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
