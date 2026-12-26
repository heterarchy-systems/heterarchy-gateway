"""Validation, normalization, and process-local cache helpers for Console runtime settings."""

import ipaddress
import re
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

_DOMAIN_LABEL_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z"
)
_LOOPBACK_HOST_NAMES: Final[tuple[str, ...]] = ("127.0.0.1", "localhost", "::1")


class _RuntimeSettingsCache:
    """Process-local mirror of persisted and settings-bound Console runtime settings."""

    __slots__ = (
        "env_console_media_dir",
        "env_excluded_build_root",
        "env_public_origin",
        "env_rust_build_root",
        "excluded_build_root",
        "public_domain",
    )

    def __init__(self) -> None:
        """Initialize empty process-local runtime settings slots.

        Args:
            None.
        Return:
            None.
        """
        self.public_domain: str | None = None
        self.excluded_build_root: str | None = None
        self.env_public_origin: str | None = None
        self.env_excluded_build_root: str | None = None
        self.env_rust_build_root: str | None = None
        self.env_console_media_dir: Path | None = None


_CACHE: Final[_RuntimeSettingsCache] = _RuntimeSettingsCache()


def reset_runtime_settings_cache() -> None:
    """Clear process-local cached runtime settings on application startup or teardown.

    Args:
        None.
    Return:
        None.
    """
    _CACHE.public_domain = None
    _CACHE.excluded_build_root = None
    _CACHE.env_public_origin = None
    _CACHE.env_excluded_build_root = None
    _CACHE.env_rust_build_root = None
    _CACHE.env_console_media_dir = None


def sync_runtime_env_defaults(
    *,
    public_origin: str | None,
    excluded_build_root: str | None,
    rust_build_root: str | None,
    console_media_dir: Path | None,
) -> None:
    """Bind validated GatewayRuntimeSettings env defaults into process-local cache.

    Args:
        public_origin: Validated GATEWAY_PUBLIC_ORIGIN override or None.
        excluded_build_root: Validated excluded build root override or None.
        rust_build_root: Validated Rust build root override or None.
        console_media_dir: Validated console media staging directory override or None.
    Return:
        None.
    """
    _CACHE.env_public_origin = public_origin
    _CACHE.env_excluded_build_root = excluded_build_root
    _CACHE.env_rust_build_root = rust_build_root
    _CACHE.env_console_media_dir = console_media_dir


def cached_console_media_dir() -> Path | None:
    """Read the settings-bound staged media directory override from memory.

    Args:
        None.
    Return:
        Configured absolute Path override or None.
    """
    result = _CACHE.env_console_media_dir
    return result


def sync_cached_public_domain(*, value: str | None) -> None:
    """Synchronize the in-memory configured HTTPS public domain cache.

    Args:
        value: Normalized HTTPS origin without trailing slash, or None when cleared.
    Return:
        None.
    """
    _CACHE.public_domain = value


def sync_cached_excluded_build_root(*, value: str | None) -> None:
    """Synchronize the in-memory excluded build root directory cache.

    Args:
        value: Normalized clean absolute POSIX directory path, or None when cleared.
    Return:
        None.
    """
    _CACHE.excluded_build_root = value


def cached_public_domain() -> str | None:
    """Read the last DB-synchronized HTTPS public domain from memory.

    Args:
        None.
    Return:
        Normalized HTTPS origin or None.
    """
    result = _CACHE.public_domain
    return result


def cached_excluded_build_root() -> str | None:
    """Read the last DB-synchronized excluded build root path from memory.

    Args:
        None.
    Return:
        Normalized absolute POSIX directory path or None.
    """
    result = _CACHE.excluded_build_root
    return result


def _format_validated_public_host(*, hostname: str) -> str:
    """Validate that a parsed URL hostname is a non-loopback public host and format it.

    Args:
        hostname: Lowercase hostname returned by urlsplit.
    Return:
        Formatted host component (bracketed when IPv6).
    Raises:
        ValueError: Hostname is loopback, unspecified, single-label, or malformed.
    """
    if not hostname or hostname in _LOOPBACK_HOST_NAMES or hostname.endswith(".localhost"):
        raise ValueError("public_domain must target a non-loopback public host")
    try:
        ip_value = ipaddress.ip_address(hostname)
    except ValueError:
        ip_value = None
    if ip_value is not None:
        if not ip_value.is_global:
            raise ValueError(
                "public_domain IP literal must be a globally routable public IP address"
            )
        formatted_ip = f"[{ip_value.compressed}]" if ip_value.version == 6 else ip_value.compressed
        return formatted_ip
    if "." not in hostname:
        raise ValueError("public_domain hostname must include a domain dot")
    labels = hostname.split(".")
    if any(not _DOMAIN_LABEL_PATTERN.fullmatch(label) for label in labels) or labels[-1].isdigit():
        raise ValueError("public_domain contains an invalid DNS hostname")
    return hostname


def normalize_public_domain(*, raw: str | None) -> str | None:
    """Validate and normalize an optional public HTTPS domain origin.

    Args:
        raw: Candidate domain or HTTPS origin, or None/blank to clear.
    Return:
        Normalized ``https://host[:port]`` origin without trailing slash, or None.
    Raises:
        ValueError: Input uses HTTP, credentials, loopback, path, query, or invalid host/port.
    """
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("public_domain must not contain whitespace or control characters")
    if "?" in cleaned or "#" in cleaned:
        raise ValueError("public_domain must not include query parameters or fragments")
    candidate = cleaned if "://" in cleaned else f"https://{cleaned}"
    parts = urlsplit(candidate)
    if parts.scheme != "https":
        raise ValueError("public_domain must use the https scheme")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("public_domain must not include credentials")
    if parts.query or parts.fragment or parts.path not in {"", "/"}:
        raise ValueError("public_domain must be a bare origin without a path, query, or fragment")
    if parts.netloc.endswith(":"):
        raise ValueError("public_domain contains an empty port")
    try:
        port = parts.port
    except ValueError as error:
        raise ValueError("public_domain contains an invalid port") from error
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("public_domain port must be between 1 and 65535")
    host_str = _format_validated_public_host(hostname=parts.hostname or "")
    result = f"https://{host_str}:{port}" if port is not None else f"https://{host_str}"
    return result


def normalize_excluded_build_root(*, raw: str | None) -> str | None:
    """Validate and normalize an optional excluded external build root directory path.

    Args:
        raw: Candidate absolute POSIX directory path, or None/blank to clear.
    Return:
        Normalized absolute POSIX directory path without trailing slash, or None.
    Raises:
        ValueError: Path is relative, root '/', contains control characters, or uses '.'/'..'.
    """
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("excluded_build_root must not contain NUL or control characters")
    if not cleaned.startswith("/"):
        raise ValueError("excluded_build_root must be an absolute POSIX path")
    normalized = cleaned.rstrip("/")
    if not normalized:
        raise ValueError("excluded_build_root cannot be '/'")
    raw_segments = normalized[1:].split("/")
    path_parts = Path(normalized).parts
    if (
        any(segment in {"", ".", ".."} for segment in raw_segments)
        or "." in path_parts
        or ".." in path_parts
    ):
        raise ValueError("excluded_build_root must not contain empty, '.' or '..' segments")
    return normalized


def load_env_public_origin() -> str | None:
    """Return the startup-validated GATEWAY_PUBLIC_ORIGIN bound from GatewayRuntimeSettings.

    Args:
        None.
    Return:
        Normalized HTTPS origin from GatewayRuntimeSettings, or None when unset.
    """
    result = _CACHE.env_public_origin
    return result


def effective_forbidden_build_roots(extra_root: str | None = None) -> tuple[Path, ...]:
    """Resolve active excluded build root directories from DB cache and GatewayRuntimeSettings.

    Args:
        extra_root: Optional explicit build root override evaluated ahead of cached/env roots.
    Return:
        Deduplicated tuple of canonical Path objects for prohibited build directories.
    """
    candidates = (
        extra_root,
        cached_excluded_build_root(),
        _CACHE.env_excluded_build_root,
        _CACHE.env_rust_build_root,
    )
    ordered: list[Path] = []
    seen: set[str] = set()
    for raw_candidate in candidates:
        if raw_candidate is None:
            continue
        normalized = normalize_excluded_build_root(raw=raw_candidate)
        if normalized is not None and normalized not in seen:
            seen.add(normalized)
            ordered.append(Path(normalized))
    result = tuple(ordered)
    return result


def is_under_forbidden_build_root(*, path: Path, extra_root: str | None = None) -> bool:
    """Return True when path resides at or inside any active excluded build root directory.

    Args:
        path: Candidate raw or resolved filesystem Path.
        extra_root: Optional explicit excluded build root path to include in the check.
    Return:
        True when path matches or is nested inside an excluded build root, else False.
    """
    for root in effective_forbidden_build_roots(extra_root=extra_root):
        if path.is_relative_to(root):
            return True
        resolved_root = root.resolve(strict=False)
        if path.is_relative_to(resolved_root):
            return True
    return False


def _sensitive_workspace_roots() -> tuple[Path, ...]:
    """Return canonical system and credential directories forbidden as workspace roots.

    Args:
        None.
    Return:
        Tuple of canonical Path prefixes that must never be exposed as workspace roots.
    """
    home_dir = Path.home().resolve(strict=False)
    raw_roots: tuple[Path, ...] = (
        Path("/etc"),
        Path("/private/etc"),
        Path("/var/run"),
        Path("/private/var/run"),
        Path("/proc"),
        Path("/sys"),
        Path("/dev"),
        home_dir / ".ssh",
        home_dir / ".aws",
        home_dir / ".gnupg",
        home_dir / ".heterarchy",
        home_dir / ".config" / "heterarchy-orchestration",
        home_dir / ".kube",
        home_dir / ".docker",
    )
    resolved_roots: list[Path] = []
    seen: set[Path] = set()
    for candidate in raw_roots:
        for variant in (candidate, candidate.resolve(strict=False)):
            if variant not in seen:
                seen.add(variant)
                resolved_roots.append(variant)
    result = tuple(resolved_roots)
    return result


def is_forbidden_workspace_directory(*, resolved_dir: Path) -> bool:
    """Return True when a canonical directory targets '/', excluded build roots, or sensitive dirs.

    Args:
        resolved_dir: Canonicalized absolute directory Path.
    Return:
        True when the directory is forbidden as a Console/Discussion/Project workspace root.
    """
    if resolved_dir.parent == resolved_dir:
        return True
    if is_under_forbidden_build_root(path=resolved_dir):
        return True
    for forbidden_root in _sensitive_workspace_roots():
        if resolved_dir.is_relative_to(forbidden_root):
            return True
    return False


def is_oauth_enabled_for_origin(
    *,
    origin: str,
    configured_public_domain: str | None,
) -> bool:
    """Determine whether OAuth 2.0 remote MCP discovery is enabled for the active origin.

    Args:
        origin: Effective externally visible origin without trailing slash.
        configured_public_domain: Explicit HTTPS public domain from DB or environment, if set.
    Return:
        False only when no public domain is configured and origin is loopback HTTP; else True.
    """
    if configured_public_domain is not None:
        return True
    parts = urlsplit(origin)
    if parts.scheme != "http":
        return True
    result = parts.hostname not in _LOOPBACK_HOST_NAMES
    return result
