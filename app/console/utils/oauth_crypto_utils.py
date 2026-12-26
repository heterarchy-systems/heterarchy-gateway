"""Pure cryptographic, scope, redirect, and PKCE helpers for OAuth 2.0 / MCP."""

import base64
import hashlib
import hmac
from urllib.parse import urlsplit

from app.console.application.inner_dto.console_oauth_mcp_dto import OAuthClientRecord
from app.console.exceptions.console_exceptions import OAuthGrantError
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    MCP_SCOPES,
    OAuthPkceMethodEnum,
)


def sha256_hex(*, value: str) -> str:
    """Hash a secret for storage.

    Args:
        value: Secret text.
    Return:
        Hex SHA-256 digest.
    """
    result = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return result


def normalize_scope(*, raw: str) -> str:
    """Restrict a requested scope string to supported MCP scopes.

    Args:
        raw: Space-delimited requested scopes.
    Return:
        Space-delimited granted scopes (all supported scopes when none match).
    """
    requested = [item for item in raw.split() if item in MCP_SCOPES]
    result = " ".join(dict.fromkeys(requested)) or " ".join(MCP_SCOPES)
    return result


def is_loopback_redirect(*, uri: str) -> bool:
    """Report whether a redirect URI targets a safe loopback native-app listener.

    Args:
        uri: Redirect URI.
    Return:
        True for clean http(s) URIs on localhost/127.0.0.1/::1 without fragments or userinfo.
    """
    if not uri or len(uri) > 2048 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in uri):
        return False
    if "#" in uri:
        return False
    parts = urlsplit(uri)
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False
    try:
        _ = parts.port
    except ValueError:
        return False
    result = (
        parts.scheme in {"http", "https"}
        and parts.hostname is not None
        and parts.hostname.lower() in {"localhost", "127.0.0.1", "::1"}
    )
    return result


def is_valid_oauth_redirect_uri(*, uri: str) -> bool:
    """Validate an OAuth 2.0 redirect URI against open-redirect and unsafe-scheme attacks.

    Permits only HTTPS URIs with a non-empty host or HTTP loopback native-app URIs, rejecting
    ``javascript:``, ``data:``, fragments, userinfo credentials, whitespace, and control chars.

    Args:
        uri: Candidate OAuth 2.0 redirect URI string.
    Return:
        True when the redirect URI conforms to OAuth 2.0 / OAuth 2.1 security requirements.
    """
    if not uri or len(uri) > 2048 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in uri):
        return False
    if "#" in uri:
        return False
    parts = urlsplit(uri)
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False
    try:
        _ = parts.port
    except ValueError:
        return False
    if parts.scheme == "http":
        return is_loopback_redirect(uri=uri)
    result = parts.scheme == "https" and bool(parts.hostname)
    return result


def is_matching_mcp_resource(
    *,
    presented_resource: str,
    allowed_resources: tuple[str, ...],
) -> bool:
    """Validate an optional RFC 8707 resource indicator against allowed MCP endpoint URIs.

    Args:
        presented_resource: Client-supplied ``resource`` parameter (empty when omitted).
        allowed_resources: Canonical ``<origin>/mcp`` URIs accepted by this gateway.
    Return:
        True when omitted or matching one of the allowed MCP endpoint URIs.
    """
    normalized = presented_resource.strip().rstrip("/")
    if not normalized:
        return True
    accepted = {candidate.strip().rstrip("/") for candidate in allowed_resources if candidate}
    result = normalized in accepted
    return result


def verify_client_secret(*, client: OAuthClientRecord, presented: str) -> None:
    """Verify a confidential client's secret.

    Args:
        client: Registered client.
        presented: Presented secret (may be empty for public clients).
    Return:
        None.
    Raises:
        OAuthGrantError: The secret is missing or wrong for a confidential client.
    """
    if client.secret_sha256 is None:
        return
    if not hmac.compare_digest(client.secret_sha256, sha256_hex(value=presented)):
        raise OAuthGrantError(
            error="invalid_client",
            description="client authentication failed",
        )


def verify_pkce(*, code_challenge: str, method: str, verifier: str) -> bool:
    """Verify a PKCE code_verifier against the stored challenge.

    Args:
        code_challenge: Stored challenge.
        method: S256 or plain.
        verifier: Presented code_verifier.
    Return:
        True when the verifier matches.
    """
    if (
        not verifier
        or not verifier.isascii()
        or any(ord(ch) <= 32 or ord(ch) == 127 for ch in verifier)
    ):
        return False
    if method.lower() == OAuthPkceMethodEnum.PLAIN.value:
        plain_match = hmac.compare_digest(code_challenge, verifier)
        return plain_match
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    result = hmac.compare_digest(code_challenge, expected)
    return result
