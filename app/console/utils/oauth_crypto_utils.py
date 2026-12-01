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
    """Report whether a redirect URI targets a loopback native-app listener.

    Args:
        uri: Redirect URI.
    Return:
        True for http(s) URIs on localhost/127.0.0.1/::1.
    """
    parts = urlsplit(uri)
    result = parts.scheme in {"http", "https"} and parts.hostname in {
        "localhost",
        "127.0.0.1",
        "::1",
    }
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
        raise OAuthGrantError("invalid_client", "client authentication failed")


def verify_pkce(*, code_challenge: str, method: str, verifier: str) -> bool:
    """Verify a PKCE code_verifier against the stored challenge.

    Args:
        code_challenge: Stored challenge.
        method: S256 or plain.
        verifier: Presented code_verifier.
    Return:
        True when the verifier matches.
    """
    if not verifier:
        return False
    if method.lower() == OAuthPkceMethodEnum.PLAIN.value:
        plain_match = hmac.compare_digest(code_challenge, verifier)
        return plain_match
    digest = hashlib.sha256(verifier.encode("ascii", errors="ignore")).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    result = hmac.compare_digest(code_challenge, expected)
    return result
