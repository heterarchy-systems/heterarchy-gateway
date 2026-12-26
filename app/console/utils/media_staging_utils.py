"""Safe raster media staging, magic-byte validation, and confinement helpers for Console BFF."""

import base64
import binascii
import os
import re
import stat
from collections.abc import Sequence
from pathlib import Path
from typing import Final
from uuid import uuid4

from app.console.exceptions.console_exceptions import (
    console_invalid_error,
    console_not_found_error,
)
from app.console.utils.runtime_settings_utils import (
    cached_console_media_dir,
    effective_forbidden_build_roots,
    is_under_forbidden_build_root,
)
from app.shared.types.wire_scalar_types import reject_control_chars
from app.shared.utils.file_safety import is_regular_non_symlink_file

MAX_ATTACHED_IMAGES: Final[int] = 4
MAX_SINGLE_IMAGE_BYTES: Final[int] = 10_485_760
MAX_TOTAL_IMAGE_BYTES: Final[int] = 20_971_520
_MAX_BASE64_ITEM_CHARS: Final[int] = 14_500_000
_MAX_FILENAME_CHARS: Final[int] = 200
_MAGIC_HEADER_BYTES: Final[int] = 12
MEDIA_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-f0-9]{32}\Z")
_DATA_URL_PREFIX_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^data:([A-Za-z0-9.+/-]+);base64,",
    re.IGNORECASE,
)
_ALLOWED_MIME_TO_EXTENSION: Final[dict[str, str]] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_ALLOWED_EXTENSIONS: Final[tuple[str, ...]] = (".png", ".jpg", ".webp", ".gif")
_PNG_MAGIC: Final[bytes] = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC: Final[bytes] = b"\xff\xd8\xff"
_GIF_MAGICS: Final[tuple[bytes, bytes]] = (b"GIF87a", b"GIF89a")


def _is_under_forbidden_build_prefix(*, path: Path) -> bool:
    """Return True when ``path`` points inside any active excluded build root tree.

    Args:
        path: Resolved or raw filesystem path.
    Return:
        True when inside any active excluded build root, else False.
    """
    _ = effective_forbidden_build_roots
    result = is_under_forbidden_build_root(path=path)
    return result


def resolve_media_staging_dir() -> Path:
    """Resolve the canonical local directory used to stage validated raster images.

    Uses the startup-validated ``console_media_dir`` from ``GatewayRuntimeSettings`` when
    configured, defaulting to ``~/.heterarchy/runtime/media``, and never permits paths inside
    configured excluded build root directories.

    Args:
        None.
    Return:
        Canonical Path object pointing to the media staging directory.
    """
    override = cached_console_media_dir()
    candidate = (
        override.expanduser()
        if override is not None
        else Path.home() / ".heterarchy" / "runtime" / "media"
    )
    if _is_under_forbidden_build_prefix(path=candidate):
        raise ValueError("Media staging directory cannot reside under an excluded build root")
    result = candidate
    return result


def ensure_media_staging_dir() -> Path:
    """Ensure the canonical media staging directory exists as a 0o700 non-symlink directory.

    Args:
        None.
    Return:
        Resolved canonical media staging directory Path.
    """
    try:
        media_dir = resolve_media_staging_dir()
    except ValueError as error:
        raise console_invalid_error(message=str(error)) from error
    if media_dir.is_symlink():
        raise console_invalid_error(message="Media staging directory must not be a symbolic link")
    media_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(media_dir, 0o700)
    resolved = media_dir.resolve(strict=True)
    if _is_under_forbidden_build_prefix(path=resolved) or not resolved.is_dir():
        raise console_invalid_error(message="Media staging directory is unavailable")
    result = resolved
    return result


def detect_raster_image_type(*, data: bytes) -> tuple[str, str] | None:
    """Inspect leading magic bytes and return canonical ``(media_type, extension)`` or None.

    Accepts strictly PNG, JPEG, WebP, and GIF; rejects SVG, HTML, scripts, and all other payloads.

    Args:
        data: Leading bytes (at least 12 bytes recommended) or full image payload.
    Return:
        Tuple of ``(canonical_mime, canonical_extension)`` or None when unrecognized.
    """
    if data.startswith(_PNG_MAGIC):
        result: tuple[str, str] | None = ("image/png", ".png")
        return result
    if data.startswith(_JPEG_MAGIC):
        result = ("image/jpeg", ".jpg")
        return result
    if len(data) >= _MAGIC_HEADER_BYTES and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        result = ("image/webp", ".webp")
        return result
    if data.startswith(_GIF_MAGICS):
        result = ("image/gif", ".gif")
        return result
    result = None
    return result


def normalize_declared_media_type(*, media_type: str) -> str:
    """Validate that a caller-declared MIME type is one of the 4 allowed raster types.

    Args:
        media_type: Declared MIME string from upload input.
    Return:
        Canonical lowercase MIME type (``image/png``, ``image/jpeg``, ``image/webp``, ``image/gif``).
    """
    cleaned = media_type.strip().lower()
    if cleaned not in _ALLOWED_MIME_TO_EXTENSION:
        raise console_invalid_error(
            message=(
                f"Unsupported mediaType '{media_type}'. "
                "Allowed formats: image/png, image/jpeg, image/webp, image/gif."
            )
        )
    result = cleaned
    return result


def _strip_optional_data_url_prefix(*, raw_data: str, expected_media_type: str) -> str:
    """Strip an optional matching ``data:image/...;base64,`` prefix and reject spoofed prefixes.

    Args:
        raw_data: Raw base64 or data-URL string supplied by caller.
        expected_media_type: Canonical declared raster MIME type.
    Return:
        Base64 payload text ready for strict decoding.
    """
    cleaned = raw_data.strip()
    if len(cleaned) > _MAX_BASE64_ITEM_CHARS:
        raise console_invalid_error(message="Encoded image payload exceeds the 10 MiB limit")
    match = _DATA_URL_PREFIX_PATTERN.match(cleaned)
    if match is None:
        result = cleaned
        return result
    prefix_mime = match.group(1).strip().lower()
    if prefix_mime != expected_media_type:
        raise console_invalid_error(
            message=(
                f"Data URL media type '{prefix_mime}' does not match declared '{expected_media_type}'"
            )
        )
    result = cleaned[match.end() :]
    return result


def _sanitize_image_filename(*, raw_name: str, fallback_extension: str) -> str:
    """Produce a safe single-segment display filename without path separators or control chars.

    Args:
        raw_name: Client-supplied image filename.
        fallback_extension: Canonical file extension derived from verified magic bytes.
    Return:
        Clean bounded display filename.
    """
    trimmed = raw_name.strip().replace("\\", "/")
    leaf = trimmed.rsplit("/", 1)[-1].strip()
    cleaned = "".join(ch for ch in leaf if ord(ch) >= 32 and ch != "\x7f")
    bounded = cleaned[:_MAX_FILENAME_CHARS].strip()
    if not bounded or bounded in {".", ".."}:
        result = f"image{fallback_extension}"
        return result
    result = bounded
    return result


def decode_and_verify_base64_image(
    *,
    name: str,
    declared_media_type: str,
    data_base64: str,
) -> tuple[bytes, str, str, str]:
    """Decode strict base64 image data and verify raster magic bytes and 1..=10 MiB bounds.

    Args:
        name: Client-supplied original filename.
        declared_media_type: Declared MIME type from upload item.
        data_base64: Strict base64 string with optional matching data-URL prefix.
    Return:
        Tuple of ``(raw_bytes, canonical_media_type, canonical_extension, sanitized_name)``.
    """
    canonical_declared = normalize_declared_media_type(media_type=declared_media_type)
    b64_body = _strip_optional_data_url_prefix(
        raw_data=data_base64,
        expected_media_type=canonical_declared,
    )
    try:
        raw_bytes = base64.b64decode(b64_body, validate=True)
    except (binascii.Error, ValueError) as error:
        raise console_invalid_error(
            message="Image dataBase64 is not valid strict base64"
        ) from error
    if not 1 <= len(raw_bytes) <= MAX_SINGLE_IMAGE_BYTES:
        raise console_invalid_error(
            message="Each image must be between 1 byte and 10 MiB (10485760 bytes)"
        )
    detected = detect_raster_image_type(data=raw_bytes)
    if detected is None or detected[0] != canonical_declared:
        raise console_invalid_error(
            message=(
                "Image content failed raster magic-byte verification "
                "(only valid PNG, JPEG, WebP, and GIF images are permitted)"
            )
        )
    sanitized_name = _sanitize_image_filename(raw_name=name, fallback_extension=detected[1])
    result = (raw_bytes, detected[0], detected[1], sanitized_name)
    return result


def write_staged_media_atomic(
    *,
    media_dir: Path,
    raw_bytes: bytes,
    extension: str,
) -> tuple[str, Path]:
    """Write validated raster bytes atomically to ``<media_dir>/<mediaId><extension>`` (0o600).

    Args:
        media_dir: Verified non-symlink staging directory.
        raw_bytes: Verified raster image bytes.
        extension: Canonical extension derived from verified magic bytes.
    Return:
        Tuple of ``(media_id, canonical_staged_path)``.
    """
    media_id = uuid4().hex
    target_path = media_dir / f"{media_id}{extension}"
    temp_path = media_dir / f".{media_id}.{uuid4().hex[:8]}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(temp_path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, target_path)
        os.chmod(target_path, 0o600)
    except OSError:
        temp_path.unlink(missing_ok=True)
        raise
    resolved = target_path.resolve(strict=True)
    result = (media_id, resolved)
    return result


def _read_magic_header_and_size(*, path: Path) -> tuple[bytes, int] | None:
    """Open a regular non-symlink file with ``O_NOFOLLOW`` and read its 12-byte header and size.

    Args:
        path: Candidate staged raster image file path.
    Return:
        Tuple of ``(leading_bytes, size_bytes)`` or None when unsafe, empty, or oversized.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        result = None
        return result
    try:
        file_stat = os.fstat(fd)
        if (
            not stat.S_ISREG(file_stat.st_mode)
            or not 1 <= file_stat.st_size <= MAX_SINGLE_IMAGE_BYTES
        ):
            os.close(fd)
            result = None
            return result
        with os.fdopen(fd, "rb") as handle:
            header = handle.read(_MAGIC_HEADER_BYTES)
    except OSError:
        result = None
        return result
    result = (header, file_stat.st_size)
    return result


def resolve_staged_media_file(*, media_id: str) -> tuple[Path, str]:
    """Locate and re-verify a staged raster media file by its 32-hex ``media_id``.

    Args:
        media_id: Candidate 32-character lowercase hexadecimal media identifier.
    Return:
        Tuple of ``(canonical_file_path, verified_media_type)``.
    Raises:
        HTTPException: 422 on malformed/traversal id, 404 when absent or unsafe.
    """
    if MEDIA_ID_PATTERN.fullmatch(media_id) is None:
        raise console_invalid_error(message="Invalid media identifier")
    try:
        media_dir = resolve_media_staging_dir()
    except ValueError as error:
        raise console_invalid_error(message=str(error)) from error
    if media_dir.is_symlink() or not media_dir.is_dir():
        raise console_not_found_error(message="Media asset not found")
    media_dir_real = media_dir.resolve(strict=True)
    for extension in _ALLOWED_EXTENSIONS:
        candidate = media_dir_real / f"{media_id}{extension}"
        if not is_regular_non_symlink_file(path=candidate):
            continue
        resolved = candidate.resolve(strict=True)
        if resolved.parent != media_dir_real:
            continue
        inspected = _read_magic_header_and_size(path=resolved)
        if inspected is None:
            continue
        detected = detect_raster_image_type(data=inspected[0])
        if detected is not None and detected[1] == extension:
            found = (resolved, detected[0])
            return found
    raise console_not_found_error(message="Media asset not found")


def _validate_single_staged_image_path(
    *,
    raw_path: str,
    media_dir_real: Path,
    label: str,
) -> tuple[str, int]:
    """Validate one candidate staged image path inside ``media_dir_real`` and return ``(path, size)``.

    Args:
        raw_path: Candidate absolute staged image path supplied by caller.
        media_dir_real: Resolved canonical media staging directory root.
        label: Field label included in validation errors.
    Return:
        Tuple of ``(canonical_path_str, byte_size)``.
    """
    cleaned = reject_control_chars(value=raw_path.strip(), allow_newlines=False, label=label)
    candidate = Path(cleaned)
    if (
        not cleaned
        or not candidate.is_absolute()
        or ".." in candidate.parts
        or _is_under_forbidden_build_prefix(path=candidate)
    ):
        raise ValueError(f"{label} entries must be clean absolute paths inside staged media")
    if not is_regular_non_symlink_file(path=candidate):
        raise ValueError(f"{label} must reference an existing regular non-symlink staged image")
    resolved = candidate.resolve(strict=True)
    if resolved.parent != media_dir_real or _is_under_forbidden_build_prefix(path=resolved):
        raise ValueError(
            f"{label} must reside directly inside the canonical staged media directory"
        )
    inspected = _read_magic_header_and_size(path=resolved)
    if inspected is None:
        raise ValueError(f"{label} must reference a 1 byte..10 MiB regular staged image")
    detected = detect_raster_image_type(data=inspected[0])
    if detected is None:
        raise ValueError(f"{label} failed raster magic-byte verification (PNG/JPEG/WebP/GIF only)")
    result = (str(resolved), inspected[1])
    return result


def validate_staged_image_paths(
    *,
    raw_paths: Sequence[str],
    label: str = "imagePaths",
) -> list[str]:
    """Validate up to 4 staged local raster image paths inside ``~/.heterarchy/runtime/media``.

    Args:
        raw_paths: Sequence of candidate staged image paths supplied on a request.
        label: Field label included in validation error messages.
    Return:
        Ordered list of canonical resolved staged image path strings.
    Raises:
        ValueError: Count exceeds 4, total exceeds 20 MiB, path escapes media dir, or magic invalid.
    """
    if not raw_paths:
        empty: list[str] = []
        return empty
    if len(raw_paths) > MAX_ATTACHED_IMAGES:
        raise ValueError(f"{label} cannot include more than {MAX_ATTACHED_IMAGES} images")
    media_dir = resolve_media_staging_dir()
    if media_dir.is_symlink() or not media_dir.is_dir():
        raise ValueError(f"{label} references staged media before staging directory exists")
    media_dir_real = media_dir.resolve(strict=True)
    total_bytes = 0
    canonical_paths: list[str] = []
    for raw_path in raw_paths:
        canonical, size_bytes = _validate_single_staged_image_path(
            raw_path=raw_path,
            media_dir_real=media_dir_real,
            label=label,
        )
        total_bytes += size_bytes
        if total_bytes > MAX_TOTAL_IMAGE_BYTES:
            raise ValueError(
                f"{label} combined image size exceeds the 20 MiB ({MAX_TOTAL_IMAGE_BYTES} byte) limit"
            )
        canonical_paths.append(canonical)
    result = canonical_paths
    return result
