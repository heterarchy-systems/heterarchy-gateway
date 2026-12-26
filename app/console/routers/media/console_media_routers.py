"""HTTP routes for staging and safely serving Console raster media attachments."""

from dishka.integrations.fastapi import DishkaRoute
from fastapi import APIRouter, Depends, status
from fastapi.responses import FileResponse

from app.console.application.console_media_app import ConsoleMediaApplication
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.media.console_media_schema import (
    StageConsoleMediaRequest,
    StageConsoleMediaResponse,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.console.utils.media_staging_utils import resolve_staged_media_file

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-media"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)

_MEDIA_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'",
    "Cache-Control": "private, max-age=86400",
}


@router.post(
    "/media",
    response_model=StageConsoleMediaResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
def stage_console_media_route(
    payload: StageConsoleMediaRequest,
) -> StageConsoleMediaResponse:
    """Validate and stage 1..=4 raster images under the canonical local runtime media directory."""
    result = ConsoleMediaApplication().stage_images(request=payload)
    return result


@router.get(
    "/media/{media_id}",
    response_class=FileResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
def read_console_media_route(media_id: str) -> FileResponse:
    """Serve one previously staged raster image with strict nosniff and CSP headers."""
    staged_path, media_type = resolve_staged_media_file(media_id=media_id)
    result = FileResponse(
        path=staged_path,
        media_type=media_type,
        headers=dict(_MEDIA_SECURITY_HEADERS),
    )
    return result
