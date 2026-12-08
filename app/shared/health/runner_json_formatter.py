"""Structured single-line JSON log formatter matching heterarchy-runner tracing output."""

import json
import logging
from datetime import UTC, datetime
from typing import Final, override

from app.shared.types.base_types import JsonValue

_TRACING_LEVEL_MAP: Final[dict[str, str]] = {
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "WARNING": "WARN",
    "WARN": "WARN",
    "ERROR": "ERROR",
    "CRITICAL": "ERROR",
    "FATAL": "ERROR",
    "NOTSET": "TRACE",
}

_STANDARD_LOG_RECORD_ATTRS: Final[frozenset[str]] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "module",
        "msecs",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


def format_runner_target(*, logger_name: str) -> str:
    """Map a Python logger name into the Rust tracing-style ``::`` target namespace.

    Args:
        logger_name: Python ``LogRecord.name`` string.
    Return:
        Canonical Rust-style ``heterarchy_gateway::...`` or ``::``-delimited target string.
    """
    if logger_name == "uvicorn.access":
        target = "heterarchy_gateway::access"
        return target
    if logger_name in ("uvicorn.error", "uvicorn"):
        target = "heterarchy_gateway::uvicorn"
        return target
    if logger_name == "app":
        target = "heterarchy_gateway"
        return target
    if logger_name.startswith("app."):
        suffix = logger_name.removeprefix("app.").replace(".", "::")
        target = f"heterarchy_gateway::{suffix}"
        return target
    target = logger_name.replace(".", "::")
    return target


def _format_tracing_level(*, level_name: str) -> str:
    """Map Python logging level names to Rust tracing level labels.

    Args:
        level_name: Python ``LogRecord.levelname``.
    Return:
        Canonical tracing level string (``DEBUG``, ``INFO``, ``WARN``, ``ERROR``, etc.).
    """
    mapped = _TRACING_LEVEL_MAP.get(level_name, level_name)
    return mapped


def _format_utc_timestamp(*, created: float) -> str:
    """Format a POSIX epoch timestamp as UTC ISO-8601 with 6-digit microseconds and ``Z``.

    Args:
        created: ``LogRecord.created`` timestamp in seconds since Unix epoch.
    Return:
        UTC ISO-8601 string formatted as ``YYYY-MM-DDTHH:MM:SS.ffffffZ``.
    """
    formatted = datetime.fromtimestamp(created, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return formatted


def _coerce_status_code(*, raw_status: int | str) -> int | str:
    """Convert an HTTP status token to an integer when cleanly convertible.

    Args:
        raw_status: Status code argument captured from ``uvicorn.access`` log args.
    Return:
        Integer status code when convertible, otherwise string representation.
    """
    if isinstance(raw_status, int) and not isinstance(raw_status, bool):
        return raw_status
    try:
        parsed = int(raw_status)
    except ValueError:
        fallback = str(raw_status)
        return fallback
    return parsed


def _build_base_fields(*, record: logging.LogRecord) -> dict[str, JsonValue]:
    """Build initial structured ``fields`` dictionary starting with ``message``.

    Args:
        record: LogRecord being formatted.
    Return:
        Ordered dictionary beginning with ``"message"`` and optional HTTP access attributes.
    """
    if (
        record.name == "uvicorn.access"
        and isinstance(record.args, tuple)
        and len(record.args) == 5
    ):
        client_addr, method, full_path, http_version, status_code = record.args
        raw_status: int | str = (
            status_code
            if isinstance(status_code, (int, str)) and not isinstance(status_code, bool)
            else str(status_code)
        )
        access_fields: dict[str, JsonValue] = {
            "message": "completed HTTP request",
            "client_addr": str(client_addr),
            "method": str(method),
            "path": str(full_path),
            "http_version": str(http_version),
            "status": _coerce_status_code(raw_status=raw_status),
        }
        return access_fields
    default_fields: dict[str, JsonValue] = {"message": record.getMessage()}
    return default_fields


def _normalize_extra_value(*, value: JsonValue) -> JsonValue:
    """Normalize a single structured field value for compact JSON emission.

    Args:
        value: Candidate field value attached via ``extra``.
    Return:
        JSON-serializable value (primitive, list, dict, or fallback string).
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        items: list[JsonValue] = [_normalize_extra_value(value=item) for item in value]
        return items
    if isinstance(value, dict):
        nested: dict[str, JsonValue] = {
            key: _normalize_extra_value(value=item) for key, item in value.items()
        }
        return nested
    fallback: JsonValue = str(value)
    return fallback


def _merge_extra_fields(
    *,
    fields: dict[str, JsonValue],
    record: logging.LogRecord,
) -> None:
    """Merge ``extra={"fields": {...}}`` and non-standard LogRecord attributes into ``fields``.

    Args:
        fields: Mutable target fields dictionary already containing ``"message"``.
        record: Source LogRecord carrying optional extra attributes.
    Return:
        None.
    """
    record_attrs = record.__dict__
    explicit_fields = record_attrs.get("fields")
    if isinstance(explicit_fields, dict):
        for key, raw_value in explicit_fields.items():
            if not isinstance(key, str):
                continue
            if key == "message" and "message" in fields:
                continue
            fields[key] = _normalize_extra_value(value=raw_value)

    for key, raw_value in record_attrs.items():
        if key in _STANDARD_LOG_RECORD_ATTRS or key == "fields" or key.startswith("_"):
            continue
        if key in fields:
            continue
        fields[key] = _normalize_extra_value(value=raw_value)


class RunnerJsonLogFormatter(logging.Formatter):
    """Emit single-line JSON matching ``heterarchy-runner`` tracing log records."""

    @override
    def format(self, record: logging.LogRecord) -> str:
        """Serialize one LogRecord into compact JSON with timestamp, level, fields, and target.

        Args:
            record: Python logging record to format.
        Return:
            Compact single-line JSON string.
        """
        fields = _build_base_fields(record=record)
        _merge_extra_fields(fields=fields, record=record)
        if record.exc_info is not None and record.exc_info[0] is not None:
            fields["error"] = self.formatException(record.exc_info)
        payload: dict[str, JsonValue] = {
            "timestamp": _format_utc_timestamp(created=record.created),
            "level": _format_tracing_level(level_name=record.levelname),
            "fields": fields,
            "target": format_runner_target(logger_name=record.name),
        }
        result = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
        return result
