"""Pure startup validators for GatewayRuntimeSettings environment and path boundaries."""

import ipaddress
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app.shared.settings_modules.base_settings import validate_backend_origin

_MAX_SKILL_ROOTS = 16
_MAX_SKILL_ROOT_CHARS = 4096
_DOMAIN_LABEL_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_LOOPBACK_HOST_NAMES: tuple[str, ...] = ("127.0.0.1", "localhost", "::1")


def is_loopback_host(*, host: str | None) -> bool:
    """Determine whether one parsed URL host targets the local loopback interface.

    Args:
        host: Extracted URL host string or None.
    Return:
        True when host is localhost or a loopback IP address.
    """
    if host is None:
        result = False
        return result
    if host.lower() == "localhost":
        result = True
        return result
    try:
        result = ipaddress.ip_address(host).is_loopback
    except ValueError:
        result = False
    return result


def validate_skill_roots(*, value: list[str], label: str) -> list[str]:
    """Validate bounded non-empty local skill root paths.

    Args:
        value: Configured skill root paths.
        label: Field label used in validation errors.
    Return:
        Normalized skill root paths stripped of surrounding whitespace.
    """
    if len(value) > _MAX_SKILL_ROOTS:
        raise ValueError(f"{label} cannot contain more than {_MAX_SKILL_ROOTS} roots")
    normalized: list[str] = []
    for raw_root in value:
        cleaned = raw_root.strip()
        if not cleaned or len(cleaned) > _MAX_SKILL_ROOT_CHARS or "\x00" in cleaned:
            raise ValueError(f"{label} entries must be non-empty bounded paths without NUL bytes")
        normalized.append(cleaned)
    return normalized


def validate_optional_absolute_dir(*, value: Path | str | None, label: str) -> Path | None:
    """Validate an optional bounded absolute directory path without NUL bytes.

    Args:
        value: Raw directory path from settings or None.
        label: Field label used in validation errors.
    Return:
        Expanded absolute Path when configured, or None when disabled.
    """
    if value is None:
        return None
    raw = str(value).strip()
    if raw.lower() == "null":
        return None
    expanded = (
        Path(raw).expanduser()
        if raw and len(raw) <= _MAX_SKILL_ROOT_CHARS and "\x00" not in raw
        else None
    )
    if expanded is None or not expanded.is_absolute():
        raise ValueError(f"{label} must be a non-empty bounded absolute path without NUL bytes")
    return expanded


def validate_optional_public_origin(*, value: str | None) -> str | None:
    """Validate an optional HTTPS non-loopback public origin string.

    Args:
        value: Raw GATEWAY_PUBLIC_ORIGIN value or None.
    Return:
        Normalized ``https://host[:port]`` origin without trailing slash, or None.
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() == "null":
        return None
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in cleaned) or "?" in cleaned or "#" in cleaned:
        raise ValueError(
            "public_origin must not contain control chars, whitespace, query, or fragment"
        )
    candidate = cleaned if "://" in cleaned else f"https://{cleaned}"
    parts = urlsplit(candidate)
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or "@" in parts.netloc
        or parts.path not in {"", "/"}
        or parts.netloc.endswith(":")
    ):
        raise ValueError("public_origin must be a bare https:// origin without credentials or path")
    port = parts.port
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("public_origin port must be between 1 and 65535")
    hostname = parts.hostname or ""
    if not hostname or hostname in _LOOPBACK_HOST_NAMES or hostname.endswith(".localhost"):
        raise ValueError("public_origin must target a non-loopback public host")
    try:
        ip_value = ipaddress.ip_address(hostname)
    except ValueError:
        ip_value = None
    if ip_value is not None:
        if not ip_value.is_global:
            raise ValueError("public_origin IP must be globally routable")
        host_str = f"[{ip_value.compressed}]" if ip_value.version == 6 else ip_value.compressed
    else:
        labels = hostname.split(".")
        if (
            "." not in hostname
            or any(not _DOMAIN_LABEL_PATTERN.fullmatch(label) for label in labels)
            or labels[-1].isdigit()
        ):
            raise ValueError("public_origin contains an invalid DNS hostname")
        host_str = hostname
    result = f"https://{host_str}:{port}" if port is not None else f"https://{host_str}"
    return result


def validate_optional_excluded_build_root(*, value: str | None, label: str) -> str | None:
    """Validate an optional absolute POSIX excluded build root directory path.

    Args:
        value: Raw excluded build root string or None.
        label: Field label used in validation errors.
    Return:
        Normalized absolute POSIX directory path without trailing slash, or None.
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() == "null":
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError(f"{label} must not contain NUL or control characters")
    if not cleaned.startswith("/"):
        raise ValueError(f"{label} must be an absolute POSIX path")
    normalized = cleaned.rstrip("/")
    if not normalized:
        raise ValueError(f"{label} cannot be '/'")
    raw_segments = normalized[1:].split("/")
    path_parts = Path(normalized).parts
    if (
        any(segment in {"", ".", ".."} for segment in raw_segments)
        or "." in path_parts
        or ".." in path_parts
    ):
        raise ValueError(f"{label} must not contain empty, '.' or '..' segments")
    return normalized


def validate_loopback_runner_url(*, value: str) -> str:
    """Normalize and validate the loopback Runner daemon origin.

    Args:
        value: Raw Runner origin from settings or environment.
    Return:
        Validated normalized loopback Runner origin.
    """
    result = validate_backend_origin(value=value)
    parsed = httpx.URL(result)
    if parsed.raw_path != b"/":
        raise ValueError("Runner URL must be an origin without an API path")
    if not is_loopback_host(host=parsed.host):
        raise ValueError("Runner URL must target a loopback host")
    return result


def validate_alexandria_origin_url(*, value: str) -> str:
    """Normalize and validate the upstream Alexandria HTTP API origin.

    Args:
        value: Raw Alexandria origin from settings or environment.
    Return:
        Validated normalized Alexandria origin.
    """
    result = validate_backend_origin(value=value)
    if httpx.URL(result).raw_path != b"/":
        raise ValueError("Alexandria API URL must be an origin without an API path")
    return result


def validate_redis_endpoint_url(*, value: str) -> str:
    """Validate the configured Redis TCP endpoint URL.

    Args:
        value: Raw Redis URL from settings or environment.
    Return:
        Stripped validated redis:// URL string.
    """
    normalized = value.strip()
    if not normalized.startswith("redis://") or "\x00" in normalized:
        raise ValueError("Gateway redis_url must start with redis://")
    parsed = httpx.URL(normalized)
    if not parsed.host:
        raise ValueError("Gateway redis_url must include a host")
    return normalized


def ensure_media_dir_not_excluded(
    *,
    console_media_dir: Path | None,
    excluded_roots: tuple[str | None, ...],
) -> None:
    """Reject a configured console_media_dir located under any excluded build root.

    Args:
        console_media_dir: Validated optional staged media directory Path.
        excluded_roots: Configured excluded build root POSIX path strings.
    Return:
        None.
    """
    if console_media_dir is None:
        return
    for raw_root in excluded_roots:
        if raw_root is None:
            continue
        root_path = Path(raw_root)
        if console_media_dir.is_relative_to(root_path) or console_media_dir.is_relative_to(
            root_path.resolve(strict=False)
        ):
            raise ValueError("console_media_dir cannot reside under an excluded build root")
