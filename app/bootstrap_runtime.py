"""Runtime guards, ingress middleware, logging hooks, and FastAPI exception handlers."""

import logging
import sys
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.types import ASGIApp, Receive, Send
from starlette.types import Scope as AsgiScope

from app.console.utils.cli_utils import is_direct_local_request
from app.orchestration.exceptions.orchestration_exceptions import OrchestrationBackendErrorResponse
from app.orchestration.exceptions.realtime_exceptions import OrchestrationRealtimeAdmissionError
from app.shared.exception import BaseExcept, ForgeExcept, OrchestrationExcept
from app.shared.health.access_log import HealthAccessLogFilter
from app.shared.health.runner_json_formatter import RunnerJsonLogFormatter

_LOCAL_FALLBACK_BEARER_MAX_BYTES = 16_384
_RUNTIME_LOG_MAX_BYTES = 10 * 1024 * 1024
_RUNTIME_LOG_BACKUP_COUNT = 3
_DEFAULT_FORGE_CREDENTIAL_FILE = "forge-api.token"
_DEFAULT_OPERATOR_CREDENTIAL_FILE = "operator.token"
_PUBLIC_INGRESS_EXACT_PATHS: tuple[str, ...] = (
    "/health/live",
    "/health/ready",
    "/health/heartbeat",
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/mcp",
    "/.well-known/oauth-authorization-server",
    "/.well-known/openid-configuration",
    "/oauth/register",
    "/oauth/authorize",
    "/oauth/token",
    "/mcp",
)


def _is_public_ingress_allowed(*, request: Request) -> bool:
    """Report whether an incoming HTTP request is permitted under public-ingress lockdown.

    Args:
        request: Incoming FastAPI HTTP request.
    Return:
        True for direct local loopback requests or exact public OAuth/MCP/health paths.
    """
    if is_direct_local_request(request=request):
        return True
    result = request.url.path in _PUBLIC_INGRESS_EXACT_PATHS
    return result


class _PublicIngressGuardMiddleware:
    """Pure ASGI ingress guard blocking non-loopback/forwarded access to local-only routes."""

    def __init__(self, app: ASGIApp) -> None:
        """Bind the downstream ASGI application.

        Args:
            app: Wrapped FastAPI/Starlette ASGI application.
        Return:
            None.
        """
        self._app = app

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        """Enforce direct-loopback confinement for all non-public HTTP routes.

        Args:
            scope: ASGI connection scope mapping.
            receive: ASGI receive callable.
            send: ASGI send callable.
        Return:
            None.
        """
        if scope["type"] == "http" and not _is_public_ingress_allowed(request=Request(scope=scope)):
            denied = JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Route is restricted to direct local loopback access."},
            )
            await denied(scope, receive, send)
            return
        await self._app(scope, receive, send)


def _assert_no_gil() -> None:
    if sys._is_gil_enabled():
        raise RuntimeError("heterarchy-gateway requires free-threaded Python (no-GIL)")


def _is_stdio_stream_handler(*, handler: logging.Handler) -> bool:
    """Report whether a logging handler writes directly to process stdout or stderr.

    Args:
        handler: Candidate logging handler attached to a Uvicorn logger.
    Return:
        True for non-file StreamHandler instances targeting sys.stdout or sys.stderr.
    """
    if isinstance(handler, logging.FileHandler) or not isinstance(handler, logging.StreamHandler):
        return False
    return handler.stream in (sys.stdout, sys.stderr)


@dataclass(frozen=True, slots=True, kw_only=True)
class _RuntimeLoggingBindings:
    """Lifespan-scoped runtime log handlers, filters, and saved formatters for clean teardown."""

    access_logger: logging.Logger
    health_filter: HealthAccessLogFilter
    file_handler: RotatingFileHandler | None
    file_loggers: tuple[logging.Logger, ...]
    detached_access_streams: tuple[logging.Handler, ...]
    replaced_formatters: tuple[tuple[logging.Handler, logging.Formatter | None], ...]


def _attach_runtime_logging(*, log_file: Path | None) -> _RuntimeLoggingBindings:
    """Configure Runner-compatible structured JSON logging for gateway stdio and file outputs.

    Args:
        log_file: Optional expanded rotating runtime log file path.
    Return:
        Immutable _RuntimeLoggingBindings snapshot used to restore logger state on shutdown.
    """
    json_formatter = RunnerJsonLogFormatter()
    access_logger = logging.getLogger("uvicorn.access")
    error_logger = logging.getLogger("uvicorn.error")
    uvicorn_logger = logging.getLogger("uvicorn")
    app_logger = logging.getLogger("app")
    health_filter = HealthAccessLogFilter()
    access_logger.addFilter(health_filter)

    stdio_targets: tuple[logging.Logger, ...] = (
        (error_logger, uvicorn_logger, app_logger)
        if log_file is not None
        else (access_logger, error_logger, uvicorn_logger, app_logger)
    )
    replaced_formatters: list[tuple[logging.Handler, logging.Formatter | None]] = []
    seen_handler_ids: set[int] = set()
    for target_logger in stdio_targets:
        for handler in list(target_logger.handlers):
            handler_id = id(handler)
            if handler_id in seen_handler_ids or not _is_stdio_stream_handler(handler=handler):
                continue
            seen_handler_ids.add(handler_id)
            replaced_formatters.append((handler, handler.formatter))
            handler.setFormatter(json_formatter)

    file_handler: RotatingFileHandler | None = None
    file_loggers: list[logging.Logger] = []
    detached_access_streams: list[logging.Handler] = []
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=_RUNTIME_LOG_MAX_BYTES,
            backupCount=_RUNTIME_LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setFormatter(json_formatter)
        for handler in list(access_logger.handlers):
            if _is_stdio_stream_handler(handler=handler):
                access_logger.removeHandler(handler)
                detached_access_streams.append(handler)
        for target_logger in (access_logger, error_logger, app_logger):
            if file_handler not in target_logger.handlers:
                target_logger.addHandler(file_handler)
                file_loggers.append(target_logger)

    result = _RuntimeLoggingBindings(
        access_logger=access_logger,
        health_filter=health_filter,
        file_handler=file_handler,
        file_loggers=tuple(file_loggers),
        detached_access_streams=tuple(detached_access_streams),
        replaced_formatters=tuple(replaced_formatters),
    )
    return result


def _detach_runtime_logging(*, bindings: _RuntimeLoggingBindings) -> None:
    """Remove lifespan-attached handlers/filters and restore original stdio formatters.

    Args:
        bindings: Snapshot returned by _attach_runtime_logging.
    """
    bindings.access_logger.removeFilter(bindings.health_filter)
    if bindings.file_handler is not None:
        for target_logger in bindings.file_loggers:
            target_logger.removeHandler(bindings.file_handler)
        bindings.file_handler.close()
    for handler in bindings.detached_access_streams:
        bindings.access_logger.addHandler(handler)
    for handler, original_formatter in bindings.replaced_formatters:
        handler.setFormatter(original_formatter)


def _json_error_response(
    *,
    status_code: int,
    body: BaseModel,
    retry_after: str | None,
) -> JSONResponse:
    """Serialize a validated error schema into a FastAPI JSONResponse.

    Args:
        status_code: HTTP status code for the error response.
        body: Validated Pydantic error response model.
        retry_after: Optional Retry-After header value.
    Return:
        JSONResponse carrying serialized model content and optional headers.
    """
    headers = {"Retry-After": retry_after} if retry_after is not None else None
    result = JSONResponse(
        status_code=status_code,
        content=body.model_dump(mode="json"),
        headers=headers,
    )
    return result


async def _handle_forge_exception(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ForgeExcept):
        raise exc
    result = _json_error_response(
        status_code=exc.status_code,
        body=exc.to_forge_error_response(),
        retry_after=None,
    )
    return result


async def _handle_orchestration_exception(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, OrchestrationExcept):
        raise exc
    result = _json_error_response(
        status_code=exc.status_code,
        body=exc.to_orchestration_error_response(),
        retry_after=None,
    )
    return result


async def _handle_realtime_admission_exception(_request: Request, exc: Exception) -> JSONResponse:
    """Preserve the source JSON rejection and its reconnect advice before streaming.

    Args:
        _request: Current event subscription request.
        exc: Typed realtime admission error raised before response headers.
    Return:
        Validated source error response retaining its HTTP status and Retry-After.
    """
    if not isinstance(exc, OrchestrationRealtimeAdmissionError):
        raise exc
    payload = OrchestrationBackendErrorResponse.model_validate(exc.error.to_dict())
    result = _json_error_response(
        status_code=exc.status_code,
        body=payload,
        retry_after=exc.retry_after,
    )
    return result


async def _handle_base_exception(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, BaseExcept):
        raise exc
    result = _json_error_response(
        status_code=exc.status_code,
        body=exc.to_error_response(),
        retry_after=None,
    )
    return result
