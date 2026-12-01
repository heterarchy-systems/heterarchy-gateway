"""Application service managing local raster image staging and safe serving."""

from pathlib import Path

from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.media.console_media_schema import (
    StageConsoleMediaRequest,
    StageConsoleMediaResponse,
    StagedConsoleMediaItemSchema,
)
from app.console.utils.media_staging_utils import (
    MAX_TOTAL_IMAGE_BYTES,
    decode_and_verify_base64_image,
    ensure_media_staging_dir,
    resolve_staged_media_file,
    write_staged_media_atomic,
)


class ConsoleMediaApplication:
    """Coordinate magic-byte verification, atomic staging, and safe download of Console images."""

    def stage_images(self, *, request: StageConsoleMediaRequest) -> StageConsoleMediaResponse:
        """Decode, verify magic bytes/limits, and atomically stage 1..=4 raster images.

        Args:
            request: Validated upload payload carrying 1..=4 base64 images.
        Return:
            StageConsoleMediaResponse listing canonical staged paths and serving URLs.
        """
        verified_items: list[tuple[bytes, str, str, str]] = []
        total_bytes = 0
        for image in request.images:
            raw_bytes, media_type, extension, sanitized_name = decode_and_verify_base64_image(
                name=image.name,
                declared_media_type=image.media_type,
                data_base64=image.data_base64,
            )
            total_bytes += len(raw_bytes)
            if total_bytes > MAX_TOTAL_IMAGE_BYTES:
                raise console_invalid_error(
                    message=(
                        f"Combined image size exceeds the 20 MiB ({MAX_TOTAL_IMAGE_BYTES} byte) limit"
                    )
                )
            verified_items.append((raw_bytes, media_type, extension, sanitized_name))

        media_dir = ensure_media_staging_dir()
        staged_items: list[StagedConsoleMediaItemSchema] = []
        for raw_bytes, media_type, extension, sanitized_name in verified_items:
            media_id, staged_path = write_staged_media_atomic(
                media_dir=media_dir,
                raw_bytes=raw_bytes,
                extension=extension,
            )
            staged_items.append(
                StagedConsoleMediaItemSchema(
                    mediaId=media_id,
                    name=sanitized_name,
                    mediaType=media_type,
                    byteLength=len(raw_bytes),
                    stagedPath=str(staged_path),
                    url=f"/diagnostics/console/media/{media_id}",
                )
            )
        result = StageConsoleMediaResponse(items=staged_items)
        return result

    def resolve_media_file(self, *, media_id: str) -> tuple[Path, str]:
        """Resolve and re-verify one staged raster media file for download.

        Args:
            media_id: 32-character lowercase hex media identifier.
        Return:
            Tuple of ``(canonical_file_path, verified_media_type)``.
        """
        result = resolve_staged_media_file(media_id=media_id)
        return result
