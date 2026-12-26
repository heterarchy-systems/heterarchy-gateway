"""Internal immutable DTOs for Console OAuth 2.0 and Streamable HTTP MCP flows."""

from dataclasses import dataclass

from app.console.exceptions.console_exceptions import OAuthGrantError
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpEndpointInfoResponse,
    McpJsonRpcResponse,
    OAuthTokenResponse,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class OAuthClientRecord:
    """Registered OAuth client."""

    client_id: str
    redirect_uris: tuple[str, ...]
    grant_types: tuple[str, ...]
    secret_sha256: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class IssuedTokens:
    """Freshly issued bearer tokens (plaintext is returned once and never stored)."""

    access_token: str
    refresh_token: str | None
    scope: str


@dataclass(frozen=True, slots=True, kw_only=True)
class OAuthAuthorizeInput:
    """Validated query parameters from an OAuth 2.0 authorization request."""

    client_id: str
    redirect_uri: str
    response_type: str
    state: str
    code_challenge: str
    code_challenge_method: str
    scope: str
    resource: str
    allowed_resources: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class OAuthAuthorizeResult:
    """Outcome of processing an OAuth 2.0 authorization request."""

    redirect_location: str | None
    code: str
    state: str


@dataclass(frozen=True, slots=True, kw_only=True)
class OAuthTokenRequestContext:
    """HTTP-decoded inputs extracted from an OAuth 2.0 token request."""

    params: dict[str, str]
    client_id: str
    client_secret: str
    malformed_error: OAuthGrantError | None


@dataclass(frozen=True, slots=True, kw_only=True)
class OAuthTokenResult:
    """Application outcome for an OAuth 2.0 token grant."""

    tokens: OAuthTokenResponse | None
    error_code: str | None
    error_description: str | None
    status_code: int


@dataclass(frozen=True, slots=True, kw_only=True)
class McpHttpRequestContext:
    """Transport-free request metadata extracted at the MCP HTTP router boundary."""

    origin: str
    authorization: str
    accept: str
    is_proxied: bool
    raw_body: bytes


@dataclass(frozen=True, slots=True, kw_only=True)
class McpInfoOutcome:
    """Application outcome for GET /mcp metadata inspection."""

    info: McpEndpointInfoResponse | None
    reject_sse: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class McpRpcOutcome:
    """Application outcome for POST /mcp JSON-RPC handling."""

    response: McpJsonRpcResponse | None
    accepted_notification: bool
