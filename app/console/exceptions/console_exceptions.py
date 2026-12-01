"""Domain exceptions, error contracts, and HTTP error factories for the Console module."""

from typing import Annotated

from fastapi import HTTPException, status
from pydantic import Field

from app.shared.base_schema import StrictSchemaModel
from app.shared.types.http_types import (
    ResponseModelDefinition,
    ResponseModels,
    build_response_models,
)


class ConsoleErrorResponse(StrictSchemaModel):
    """FastAPI HTTPException response contract for Console and OAuth/MCP routes."""

    detail: Annotated[str, Field(description="Sanitized Console HTTP error detail.")]


CONSOLE_ERROR_RESPONSES: ResponseModels = build_response_models(
    definitions=(
        ResponseModelDefinition(
            status_code=status.HTTP_400_BAD_REQUEST,
            model=ConsoleErrorResponse,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_401_UNAUTHORIZED,
            model=ConsoleErrorResponse,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_403_FORBIDDEN,
            model=ConsoleErrorResponse,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_404_NOT_FOUND,
            model=ConsoleErrorResponse,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_409_CONFLICT,
            model=ConsoleErrorResponse,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            model=ConsoleErrorResponse,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            model=ConsoleErrorResponse,
        ),
    )
)


class OAuthGrantError(Exception):
    """OAuth token or authorization failure carrying an RFC 6749 error code."""

    def __init__(self, error: str, description: str) -> None:
        """Bind the RFC 6749 error code and description.

        Args:
            error: RFC 6749 error code such as invalid_grant.
            description: Human-readable description.
        Return:
            None.
        """
        super().__init__(f"{error}: {description}")
        self.error = error
        self.description = description


def console_conflict_error(message: str) -> HTTPException:
    """Build a 409 Conflict HTTPException.

    Args:
        message: Error detail.
    Return:
        HTTPException with 409 status.
    """
    result = HTTPException(status_code=status.HTTP_409_CONFLICT, detail=message)
    return result


def console_not_found_error(message: str) -> HTTPException:
    """Build a 404 Not Found HTTPException.

    Args:
        message: Error detail.
    Return:
        HTTPException with 404 status.
    """
    result = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=message)
    return result


def console_bad_request_error(message: str) -> HTTPException:
    """Build a 400 Bad Request HTTPException.

    Args:
        message: Error detail.
    Return:
        HTTPException with 400 status.
    """
    result = HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)
    return result


def console_forbidden_error(message: str) -> HTTPException:
    """Build a 403 Forbidden HTTPException.

    Args:
        message: Error detail.
    Return:
        HTTPException with 403 status.
    """
    result = HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=message)
    return result


def console_unauthorized_error(message: str, *, challenge: str) -> HTTPException:
    """Build a 401 Unauthorized HTTPException carrying a WWW-Authenticate header.

    Args:
        message: Error detail.
        challenge: RFC 9728 / RFC 6750 WWW-Authenticate challenge header value.
    Return:
        HTTPException with 401 status.
    """
    result = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=message,
        headers={"WWW-Authenticate": challenge},
    )
    return result


def console_invalid_error(message: str) -> HTTPException:
    """Build a 422 Unprocessable Content HTTPException.

    Args:
        message: Error detail.
    Return:
        HTTPException with 422 status.
    """
    result = HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=message)
    return result
