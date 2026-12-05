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
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            model=ConsoleErrorResponse,
        ),
        ResponseModelDefinition(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            model=ConsoleErrorResponse,
        ),
    )
)


class ConsoleSwarmPreflightError(Exception):
    """Structured preflight rejection raised during shared Forge/Orchestration verification."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        schedule_prefix: str,
    ) -> None:
        """Bind HTTP status, typed error code, operator message, and schedule prefix.

        Args:
            status_code: Public HTTP status code for Console BFF callers.
            code: Stable machine-readable Console Swarm error code.
            message: Sanitized human-readable explanation.
            schedule_prefix: Legacy schedule preflight category prefix (e.g. ``stale_scope``).
        Return:
            None.
        """
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.schedule_prefix = schedule_prefix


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


def console_too_many_requests_error(
    *,
    message: str,
    retry_after_seconds: int,
) -> HTTPException:
    """Build a 429 Too Many Requests HTTPException carrying a Retry-After header.

    Args:
        message: Sanitized rate-limit rejection detail.
        retry_after_seconds: Positive retry delay advertised in the Retry-After header.
    Return:
        HTTPException with 429 status and Retry-After header.
    """
    bounded_retry = max(1, retry_after_seconds)
    result = HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=message,
        headers={"Retry-After": str(bounded_retry)},
    )
    return result


def console_service_unavailable_error(*, message: str) -> HTTPException:
    """Build a 503 Service Unavailable HTTPException.

    Args:
        message: Sanitized upstream or coordination-store unavailability detail.
    Return:
        HTTPException with 503 status.
    """
    result = HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=message)
    return result
