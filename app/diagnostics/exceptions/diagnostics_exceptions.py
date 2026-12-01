"""Typed error response metadata and HTTPException factories for diagnostics routes."""

from fastapi import HTTPException, status

from app.diagnostics.schema.diagnostics_schema import DiagnosticsErrorDetailResponse
from app.shared.types.http_types import (
    ResponseModelDefinition,
    ResponseModels,
    build_response_models,
)

DIAGNOSTICS_NOT_FOUND_RESPONSES: ResponseModels = build_response_models(
    definitions=(
        ResponseModelDefinition(
            status_code=status.HTTP_404_NOT_FOUND,
            model=DiagnosticsErrorDetailResponse,
        ),
    )
)


def diagnostics_not_found_error(*, detail: str) -> HTTPException:
    """Build a typed 404 Not Found HTTPException for diagnostics routes.

    Args:
        detail: Sanitized diagnostics not-found detail message.
    Return:
        HTTPException carrying 404 Not Found status and detail payload.
    """
    result = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return result
